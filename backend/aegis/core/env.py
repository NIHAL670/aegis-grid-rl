"""AEGIS-Grid: Gymnasium environment (stateful implementation).

Normative semantics: docs/ENVIRONMENT.md. `oracle.py` independently
re-implements them; both must agree bit-for-bit on every state hash.

    env = GridEnv()
    obs, info = env.reset(seed=7, options={"family": "train"})
    obs, reward, terminated, truncated, info = env.step(action)

Actions are interpreted only via their canonical JSON encoding.
"""

import copy

import gymnasium as gym
import numpy as np
from gymnasium import spaces

from . import spec as S
from .canon import chain, decode_action, encode_action, sha256_hex
from .powerflow import alloc, islands, solver_for
from .rng import (S_DEMAND, S_FORECAST, S_GEN_FAIL, S_INDICATOR, S_LINE_FAIL,
                  S_SENSOR, S_WIND, noise, uniform)
from .scenario import (public_static, sample_scenario, scenario_commitment,
                       validate_scenario)

TASK_CODES = {1: "repair", 2: "maintain", 3: "inspect"}


class EnvError(RuntimeError):
    pass


# ---------------------------------------------------------------- exogenous
def _active(events, t):
    return [e for e in events if e["start"] <= t < e["end"]]


def heat_pm(sc, area, t):
    pm = 1000
    for e in _active(sc["hidden"]["heat"], t):
        if e["area"] in (-1, area):
            pm = pm * e["demand_pm"] // 1000
    return pm


def hazard_heat_pm(sc, area, t):
    pm = 1000
    for e in _active(sc["hidden"]["heat"], t):
        if e["area"] in (-1, area):
            pm = pm * e["hazard_pm"] // 1000
    return pm


def bus_demand(sc, b, t):
    pub, hid = sc["public"], sc["hidden"]
    bus = pub["buses"][b]
    W = sum(x["load_w"] for x in pub["buses"])
    day, hour = t // 24, t % 24
    base = pub["peak_nominal"] * hid["peak_pm"] // 1000 * bus["load_w"] // W
    v = base * S.DAILY_PROFILE[hour] // 1000 * S.WEEKDAY_PM[day % 7] // 1000
    v = v * (1000 + noise(hid["area_weather_scale"], sc["seed"], S_DEMAND, bus["area"], day)) // 1000
    v = v * heat_pm(sc, bus["area"], t) // 1000
    v = v * (1000 + noise(hid["bus_noise"], sc["seed"], S_DEMAND, 100 + b, t)) // 1000
    return max(0, v)


def wind_cf_nominal(sc, w, t):
    """Wind capacity factor (permille) ignoring hidden wind events."""
    hid = sc["hidden"]
    cf = (hid["wind_base_pm"][w] + noise(hid["wind_day_scale"], sc["seed"], S_WIND, w, t // 24)
          + noise(80, sc["seed"], S_WIND, 10 + w, t))
    return min(1000, max(0, cf))


def wind_available(sc, w, cap, t):
    cf = wind_cf_nominal(sc, w, t)
    for e in _active(sc["hidden"]["wind_events"], t):
        cf = cf * e["factor_pm"] // 1000
    return cap * cf // 1000


def gas_cap_total(sc, t):
    total = sum(g["cap"] for g in sc["public"]["gens"] if g["type"] == S.GAS)
    for e in _active(sc["hidden"]["gas_cap"], t):
        total = total * e["cap_pm"] // 1000
    return total


def gas_price(sc, t):
    return sc["public"]["gas_price_daily"][min(t, S.T - 1) // 24]


def crews_total(sc, t):
    n = S.N_CREW
    for e in _active(sc["hidden"]["crew_limit"], t):
        n = min(n, e["crews"])
    return n


def battery_failed(sc, i, t):
    return any(e["bat"] == i and t >= e["start"] for e in sc["hidden"]["battery_fail"])


def delivery_delay(sc, t):
    extra = 0
    for e in sc["hidden"]["fuel_disruptions"]:
        if e["start"] <= t < e["end"]:
            extra = max(extra, e["extra_delay"])
    return extra


def wind_index(sc):
    return {g["id"]: k for k, g in enumerate(g for g in sc["public"]["gens"] if g["type"] == S.WIND)}


def hydro_index(sc):
    return {g["id"]: k for k, g in enumerate(g for g in sc["public"]["gens"] if g["type"] == S.HYDRO)}


# --------------------------------------------------------------- spaces
def make_spaces():
    I = np.int64
    big = 10 ** 9

    def box(lo, hi, shape):
        return spaces.Box(lo, hi, shape=shape, dtype=I)

    obs = spaces.Dict({
        "t": box(0, S.T, ()), "hour": box(0, 23, ()), "day": box(0, 6, ()),
        "bus_load": box(0, S.MAX_TOTAL_DEMAND, (S.N_BUS,)),
        "area_forecast": box(0, S.MAX_TOTAL_DEMAND, (S.N_AREAS, S.FORECAST_H)),
        "line_status": box(0, 2, (S.N_LINE,)), "line_flow": box(-big, big, (S.N_LINE,)),
        "line_flow_valid": box(0, 1, (S.N_LINE,)), "line_overload": box(0, S.OVERLOAD_TRIP_STEPS, (S.N_LINE,)),
        "line_repair": box(0, 100, (S.N_LINE,)), "line_health": box(-1, 1000, (S.N_LINE,)),
        "line_tripped": box(0, 1, (S.N_LINE,)),
        "gen_status": box(0, 4, (S.N_GEN,)), "gen_output": box(0, 1000, (S.N_GEN,)),
        "gen_timer": box(0, 100, (S.N_GEN,)), "gen_up": box(0, S.T, (S.N_GEN,)),
        "gen_down": box(0, 10 ** 4, (S.N_GEN,)), "gen_fuel": box(-1, 10 ** 6, (S.N_GEN,)),
        "gen_lo": box(0, 1000, (S.N_GEN,)), "gen_hi": box(0, 1000, (S.N_GEN,)),
        "gen_can_start": box(0, 1, (S.N_GEN,)), "gen_can_stop": box(0, 1, (S.N_GEN,)),
        "gen_indicator": box(-big, big, (S.N_GEN,)),
        "wind_forecast": box(0, 1000, (S.TYPE_COUNTS[S.WIND], S.FORECAST_H)),
        "bat_soc": box(0, 10 ** 4, (S.N_BAT,)), "bat_lo": box(-1000, 0, (S.N_BAT,)),
        "bat_hi": box(0, 1000, (S.N_BAT,)),
        "crews_available": box(0, S.N_CREW, ()), "pending_fuel": box(0, 10 ** 6, (S.N_GEN,)),
        "gas_price": box(0, 10 ** 4, ()), "emissions_t": box(0, big, ()),
        "cost_so_far": box(-big * 10 ** 6, big * 10 ** 6, ()),
        "unserved_last": box(0, S.MAX_TOTAL_DEMAND, ()), "shed_last": box(0, S.MAX_TOTAL_DEMAND, ()),
        "cascade_rounds_last": box(0, S.MAX_CASCADE_ROUNDS, ()), "islands": box(1, S.N_BUS, ()),
        "collapse_count": box(0, S.COLLAPSE_STEPS, ()),
    })
    act = spaces.Dict({
        "dispatch": box(0, 1000, (S.N_GEN,)),
        "commit": spaces.MultiDiscrete([3] * S.N_GEN),
        "storage": box(-1000, 1000, (S.N_BAT,)),
        "shed": box(0, S.MAX_TOTAL_DEMAND, (S.N_BUS,)),
        "switch": spaces.MultiDiscrete([3] * S.N_LINE),
        "crew": box(0, 64, (S.N_CREW, 2)),
        "fuel": box(0, S.FUEL_ORDER_MAX, (S.N_GEN,)),
    })
    return obs, act


ACTION_KEYS = ("dispatch", "commit", "storage", "shed", "switch", "crew", "fuel")


class GridEnv(gym.Env):
    metadata = {"render_modes": [], "version": S.ENV_VERSION}

    def __init__(self):
        super().__init__()
        self.observation_space, self.action_space = make_spaces()
        self._sc = None
        self._st = None

    # =========================================================== lifecycle
    def reset(self, *, seed=None, options=None):
        options = options or {}
        if options.get("scenario") is not None:
            validate_scenario(options["scenario"])
            sc = copy.deepcopy(options["scenario"])
        else:
            if seed is None:
                raise EnvError("reset() needs a seed or options['scenario']")
            sc = sample_scenario(seed, options.get("family", "train"))
        self._sc = sc
        pub, hid, init = sc["public"], sc["hidden"], sc["init"]
        self._lines = {l["id"]: (l["fr"], l["to"], l["b"]) for l in pub["lines"]}
        self._topo = scenario_commitment({"lines": pub["lines"]})
        self._wind = wind_index(sc)
        self._hydro = hydro_index(sc)
        gens = pub["gens"]
        fuel = list(init["fuel"])
        for g, k in self._hydro.items():
            fuel[g] = hid["hydro_budget"][k]
        self._st = st = dict(
            t=0,
            g_status=[S.ONLINE if init["online"][g["id"]] else S.OFF for g in gens],
            g_timer=[0] * S.N_GEN, g_up=[S.GEN_MIN_UP[g["type"]] for g in gens],
            g_down=[S.GEN_MIN_DOWN[g["type"]] for g in gens],
            g_p=[0] * S.N_GEN, g_cond=list(hid["gen_cond0"]), g_fuel=fuel,
            l_damaged=[False] * S.N_LINE, l_opened=[False] * S.N_LINE,
            l_repair=[0] * S.N_LINE, l_over=[0] * S.N_LINE,
            l_health=list(hid["line_health0"]), l_flow=[0] * S.N_LINE,
            soc=list(init["soc"]), crews=[], pending=[],
            attacks_used=[False] * len(hid["line_attacks"]),
            emis_kg=0, collapse=0, cost=0, score=0, done=False, reason=None,
        )
        # initial operating point: online units at a merit-order share of demand
        for g in gens:
            if st["g_status"][g["id"]] == S.ONLINE:
                p = (g["pmin"] + g["cap"]) // 2 if g["type"] != S.WIND else 0
                st["g_p"][g["id"]] = p
        self._dem = {}
        self._wcf = {}
        self._commit = scenario_commitment(sc)
        self._chain = sha256_hex("genesis|" + self._commit)
        self._log = []
        self._meter_hold = [None] * S.N_LINE
        self._last = dict(inspected={}, unserved=0, shed=0, rounds=0, islands=1,
                          tripped=[0] * S.N_LINE)
        obs = self._observe()
        return obs, {"static": public_static(sc), "commitment": self._commit}

    def step(self, action):
        if self._st is None:
            raise EnvError("step() before reset()")
        if self._st["done"]:
            raise EnvError("step() after episode end; call reset()")
        return self._step_text(encode_action(action, S.MAX_ACTION_BYTES))

    # harness / verifier only (never exposed to agents)
    def action_log(self):
        return [r["action"] for r in self._log]

    def trace(self):
        return copy.deepcopy(self._log)

    def final_chain(self):
        return self._chain

    def commitment(self):
        return self._commit

    # ============================================================ bounds
    def gen_bounds(self, g):
        st, gen = self._st, self._sc["public"]["gens"][g]
        if st["g_status"][g] != S.ONLINE:
            return 0, 0
        if gen["type"] == S.WIND:
            return 0, gen["cap"]
        p = st["g_p"][g]
        hi = min(gen["cap"], p + gen["ramp"])
        lo = min(max(gen["pmin"], p - gen["ramp"]), hi)
        return lo, hi

    def can_start(self, g):
        st, gen = self._st, self._sc["public"]["gens"][g]
        if st["g_status"][g] != S.OFF or st["g_down"][g] < gen["min_down"]:
            return False
        if gen["type"] in S.FUELED + (S.HYDRO,) and st["g_fuel"][g] <= 0:
            return False
        return True

    def can_stop(self, g):
        st, gen = self._st, self._sc["public"]["gens"][g]
        if st["g_status"][g] == S.STARTING:
            return True
        return st["g_status"][g] == S.ONLINE and st["g_up"][g] >= gen["min_up"]

    def bat_bounds(self, i):
        st, bat = self._st, self._sc["public"]["bats"][i]
        if battery_failed(self._sc, i, st["t"]):
            return 0, 0
        hi = min(bat["pmax"], st["soc"][i])
        room = bat["emax"] - st["soc"][i]
        lo = -min(bat["pmax"], room * 1000 // S.BAT_EFF_PM)
        return lo, hi

    def crews_free(self):
        return max(0, crews_total(self._sc, self._st["t"]) - len(self._st["crews"]))

    def demand(self, t):
        v = self._dem.get(t)
        if v is None:
            v = self._dem[t] = [bus_demand(self._sc, b, t) for b in range(S.N_BUS)]
        return v

    def _cf(self, w, t):
        k = (w, t)
        v = self._wcf.get(k)
        if v is None:
            v = self._wcf[k] = wind_cf_nominal(self._sc, w, t)
        return v

    def _meas_load(self, b, t):
        if t <= 0:
            return 0
        return self.demand(t - 1)[b]

    # ========================================================== validation
    def _validate(self, a):
        st, sc = self._st, self._sc
        pub = sc["public"]
        if type(a) is not dict:
            return None, ["E_NOT_DICT"]
        errs = set()
        for k in a:
            if k not in ACTION_KEYS:
                errs.add("E_UNKNOWN_KEY")
        clean = dict(dispatch=None, commit=[0] * S.N_GEN, storage=[0] * S.N_BAT,
                     shed=[0] * S.N_BUS, switch=[0] * S.N_LINE, crew=[], fuel=[0] * S.N_GEN)

        def int_list(key, n):
            v = a.get(key)
            if type(v) is not list or len(v) != n:
                errs.add("E_SHAPE_" + key.upper())
                return None
            if any(type(x) is not int for x in v):
                errs.add("E_TYPE_" + key.upper())
                return None
            return v

        commit = clean["commit"]
        if "commit" in a:
            v = int_list("commit", S.N_GEN)
            if v is not None:
                for g, c in enumerate(v):
                    if c not in (S.KEEP, S.START, S.STOP):
                        errs.add("E_COMMIT_CODE")
                    elif c == S.START and not self.can_start(g):
                        errs.add("E_COMMIT_START")
                    elif c == S.STOP and not self.can_stop(g):
                        errs.add("E_COMMIT_STOP")
                commit = v
                clean["commit"] = v
        if "dispatch" not in a:
            errs.add("E_MISSING_DISPATCH")
        else:
            v = int_list("dispatch", S.N_GEN)
            if v is not None:
                for g, x in enumerate(v):
                    lo, hi = self.gen_bounds(g)
                    if commit[g] == S.STOP:
                        lo = hi = 0
                    if not lo <= x <= hi:
                        errs.add("E_DISPATCH_BOUNDS")
                clean["dispatch"] = v
        if "storage" in a:
            v = int_list("storage", S.N_BAT)
            if v is not None:
                for i, x in enumerate(v):
                    lo, hi = self.bat_bounds(i)
                    if not lo <= x <= hi:
                        errs.add("E_STORAGE_BOUNDS")
                clean["storage"] = v
        if "shed" in a:
            v = int_list("shed", S.N_BUS)
            if v is not None:
                for b, x in enumerate(v):
                    if not 0 <= x <= self._meas_load(b, st["t"]):
                        errs.add("E_SHED_BOUNDS")
                clean["shed"] = v
        if "switch" in a:
            v = int_list("switch", S.N_LINE)
            if v is not None:
                for l, x in enumerate(v):
                    if x not in (S.SW_KEEP, S.SW_OPEN, S.SW_CLOSE):
                        errs.add("E_SWITCH_CODE")
                    elif x == S.SW_OPEN and (st["l_damaged"][l] or st["l_opened"][l]):
                        errs.add("E_SWITCH_OPEN")
                    elif x == S.SW_CLOSE and (st["l_damaged"][l] or not st["l_opened"][l]):
                        errs.add("E_SWITCH_CLOSE")
                clean["switch"] = v
        if "crew" in a:
            v = a["crew"]
            if type(v) is not list:
                errs.add("E_SHAPE_CREW")
            else:
                tasks = []
                for item in v:
                    if (type(item) is not list or len(item) != 2
                            or any(type(x) is not int for x in item)):
                        errs.add("E_CREW_TASK")
                        continue
                    code, target = item
                    if code == 0:
                        continue
                    if code not in TASK_CODES:
                        errs.add("E_CREW_TASK")
                        continue
                    tasks.append((TASK_CODES[code], target))
                if len(tasks) > self.crews_free():
                    errs.add("E_CREW_COUNT")
                busy = {(c["kind"], c["target"]) for c in st["crews"]}
                seen = set()
                for kind, target in tasks:
                    if (kind, target) in seen or (kind, target) in busy:
                        errs.add("E_CREW_DUP")
                    seen.add((kind, target))
                    if kind in ("repair", "inspect") and not 0 <= target < S.N_LINE:
                        errs.add("E_CREW_TARGET")
                    elif kind == "maintain" and not 0 <= target < S.N_GEN:
                        errs.add("E_CREW_TARGET")
                    elif kind == "repair" and not st["l_damaged"][target]:
                        errs.add("E_REPAIR_NOT_DAMAGED")
                    elif kind == "maintain" and st["g_status"][target] != S.OFF:
                        errs.add("E_MAINTAIN_NOT_OFF")
                    elif kind == "maintain" and commit[target] == S.START:
                        errs.add("E_MAINTAIN_NOT_OFF")
                clean["crew"] = [[k, t] for k, t in tasks]
        if "fuel" in a:
            v = int_list("fuel", S.N_GEN)
            if v is not None:
                for g, x in enumerate(v):
                    gen = pub["gens"][g]
                    if x == 0:
                        continue
                    if gen["type"] not in S.FUELED:
                        errs.add("E_FUEL_TYPE")
                    elif not 0 < x <= S.FUEL_ORDER_MAX:
                        errs.add("E_FUEL_BOUNDS")
                    else:
                        pend = sum(o["mwh"] for o in st["pending"] if o["gen"] == g)
                        if st["g_fuel"][g] + pend + x > gen["fuel_cap"]:
                            errs.add("E_FUEL_CAPACITY")
                clean["fuel"] = v
        if errs:
            return None, sorted(errs)
        return clean, []

    def _hold(self):
        d = []
        for g in range(S.N_GEN):
            lo, hi = self.gen_bounds(g)
            d.append(min(max(self._st["g_p"][g], lo), hi))
        return dict(dispatch=d, commit=[0] * S.N_GEN, storage=[0] * S.N_BAT,
                    shed=[0] * S.N_BUS, switch=[0] * S.N_LINE, crew=[], fuel=[0] * S.N_GEN)

    # ========================================================== transition
    def _step_text(self, text):
        st, sc = self._st, self._sc
        pub, hid = sc["public"], sc["hidden"]
        gens, lines = pub["gens"], pub["lines"]
        t = st["t"]
        clean, errs = (None, ["E_UNENCODABLE"]) if text is None else self._validate(decode_action(text))
        valid = not errs
        if not valid:
            clean = self._hold()
        comp = dict.fromkeys(S.REWARD_COMPONENTS, 0)
        if not valid:
            comp["invalid"] = S.INVALID_PENALTY
        tripped = [0] * S.N_LINE

        # ---- 1. adversary & scripted contingencies (start of step)
        for e in hid["forced_trips"]:
            if e["t"] == t:
                if e["kind"] == "line" and not st["l_damaged"][e["id"]]:
                    st["l_damaged"][e["id"]] = True
                    tripped[e["id"]] = 1
                elif e["kind"] == "gen" and st["g_status"][e["id"]] in (S.ONLINE, S.STARTING, S.OFF):
                    self._force_out(e["id"], e["duration"])
        for e in hid["gen_attacks"]:
            if e["t"] == t:
                online = [g for g in range(S.N_GEN) if st["g_status"][g] == S.ONLINE]
                if online:
                    tgt = max(online, key=lambda g: (st["g_p"][g], -g))
                    self._force_out(tgt, e["duration"])
        for k, e in enumerate(hid["line_attacks"]):
            if st["attacks_used"][k] or t < e["tmin"]:
                continue
            cands = [l for l in range(S.N_LINE) if not st["l_damaged"][l] and not st["l_opened"][l]
                     and self._in_scope(l, e["scope"])]
            if not cands:
                continue
            load = {l: abs(st["l_flow"][l]) * 1000 // lines[l]["cap"] for l in cands}
            tgt = max(cands, key=lambda l: (load[l], -l))
            if load[tgt] >= e["theta_pm"] or t >= e["tforce"]:
                st["l_damaged"][tgt] = True
                tripped[tgt] = 1
                st["attacks_used"][k] = True

        # ---- 2. commitment, crews, switching, fuel orders
        commit = clean["commit"]
        for g in range(S.N_GEN):
            if commit[g] == S.START and st["g_status"][g] == S.OFF:
                st["g_status"][g] = S.STARTING
                st["g_timer"][g] = gens[g]["startup_t"]
                comp["startup"] += gens[g]["startup_cost"]
            elif commit[g] == S.STOP and st["g_status"][g] in (S.ONLINE, S.STARTING):
                st["g_status"][g] = S.OFF
                st["g_timer"][g] = 0
                st["g_down"][g] = 0
        inspected = {}
        for kind, target in clean["crew"]:
            if kind == "repair" and st["l_damaged"][target]:
                st["l_repair"][target] = lines[target]["repair_steps"]
                st["crews"].append(dict(kind=kind, target=target, left=lines[target]["repair_steps"]))
            elif kind == "maintain" and st["g_status"][target] == S.OFF:
                st["g_status"][target] = S.MAINT
                st["g_timer"][target] = S.MAINT_STEPS
                st["crews"].append(dict(kind=kind, target=target, left=S.MAINT_STEPS))
            elif kind == "inspect":
                st["crews"].append(dict(kind=kind, target=target, left=S.INSPECT_STEPS))
                inspected[target] = True
        for l in range(S.N_LINE):
            if clean["switch"][l] == S.SW_OPEN:
                st["l_opened"][l] = True
            elif clean["switch"][l] == S.SW_CLOSE:
                st["l_opened"][l] = False
        for g in range(S.N_GEN):
            x = clean["fuel"][g]
            if x:
                price = S.COAL_PRICE if gens[g]["type"] == S.COAL else S.OIL_PRICE
                comp["fuel_purchase"] += x * price
                due = t + S.FUEL_LEAD[gens[g]["type"]] + delivery_delay(sc, t)
                st["pending"].append(dict(gen=g, mwh=x, due=due))

        # ---- 3. exogenous conditions
        demand = list(self.demand(t))
        shed_cmd = [min(clean["shed"][b], demand[b]) for b in range(S.N_BUS)]
        load = [demand[b] - shed_cmd[b] for b in range(S.N_BUS)]

        # ---- 4. dispatch targets with physical limits
        pmax = [0] * S.N_GEN
        p = [0] * S.N_GEN
        for g in range(S.N_GEN):
            if st["g_status"][g] != S.ONLINE:
                continue
            gen = gens[g]
            cap = gen["cap"]
            if gen["type"] == S.WIND:
                cap = min(cap, wind_available(sc, self._wind[g], gen["cap"], t))
            elif gen["type"] in S.FUELED + (S.HYDRO,):
                cap = min(cap, st["g_fuel"][g])
            pmax[g] = cap
            p[g] = min(clean["dispatch"][g], cap)
        gas = [g for g in range(S.N_GEN) if gens[g]["type"] == S.GAS and st["g_status"][g] == S.ONLINE]
        gas_total = sum(p[g] for g in gas)
        gcap = gas_cap_total(sc, t)
        if gas_total > gcap:
            cut = alloc(gas_total - gcap, [p[g] for g in gas])
            for g, c in zip(gas, cut):
                p[g] -= c
        if gas_total >= gcap:
            for g in gas:
                pmax[g] = p[g]
        stor = list(clean["storage"])
        for i in range(S.N_BAT):
            if battery_failed(sc, i, t):
                stor[i] = 0

        # ---- 5. network solution with protection cascade
        rounds = 0
        while True:
            inservice = [(l, lines[l]["fr"], lines[l]["to"]) for l in range(S.N_LINE)
                         if not st["l_damaged"][l] and not st["l_opened"][l]]
            isl = islands(S.N_BUS, inservice)
            out_p, out_s, ufls, flows = self._solve(isl, p, pmax, stor, load)
            instant = [l for l, f in flows.items()
                       if abs(f) * 1000 > S.TRIP_INSTANT_PM * lines[l]["cap"]]
            if not instant or rounds >= S.MAX_CASCADE_ROUNDS:
                break
            for l in instant:
                st["l_damaged"][l] = True
                tripped[l] = 1
            rounds += 1
        line_flow = [0] * S.N_LINE
        for l, f in flows.items():
            line_flow[l] = f
        # sustained overload counters (protection relays)
        thermal_trip = []
        for l in range(S.N_LINE):
            if st["l_damaged"][l] or st["l_opened"][l]:
                st["l_over"][l] = 0
                continue
            if abs(line_flow[l]) > lines[l]["cap"]:
                st["l_over"][l] += 1
                st["l_health"][l] = max(0, st["l_health"][l] - (abs(line_flow[l]) * 1000 // lines[l]["cap"] - 1000) // 5)
                if st["l_over"][l] >= S.OVERLOAD_TRIP_STEPS:
                    thermal_trip.append(l)
            else:
                st["l_over"][l] = 0
        st["l_flow"] = line_flow

        # ---- 6. energy, fuel, storage accounting
        gp = gas_price(sc, t)
        for g in range(S.N_GEN):
            q = out_p[g]
            gen = gens[g]
            if gen["type"] == S.GAS:
                comp["gas_fuel"] += q * gp * gen["gas_rate_pm"] // 1000
            if gen["type"] in S.FUELED + (S.HYDRO,):
                st["g_fuel"][g] -= q
            comp["om"] += q * gen["om"]
            st["emis_kg"] += q * gen["emis"]
        st["g_p"] = list(out_p)
        for i in range(S.N_BAT):
            s = out_s[i]
            if s > 0:
                st["soc"][i] -= s
            elif s < 0:
                st["soc"][i] += (-s) * S.BAT_EFF_PM // 1000
        unserved = sum(ufls)
        comp["unserved"] = unserved * S.VOLL
        comp["shed"] = sum(shed_cmd) * S.SHED_COST

        # ---- 7. crews progress and costs
        comp["crew"] = len(st["crews"]) * S.CREW_COST
        still = []
        for c in st["crews"]:
            c["left"] -= 1
            if c["kind"] == "repair":
                st["l_repair"][c["target"]] = c["left"]
                if c["left"] == 0:
                    st["l_damaged"][c["target"]] = False
                    st["l_opened"][c["target"]] = True
                    st["l_health"][c["target"]] = max(st["l_health"][c["target"]], 800)
            if c["left"] > 0:
                still.append(c)
        st["crews"] = still

        # ---- 8. equipment timers, degradation, random failures
        for g in range(S.N_GEN):
            s_ = st["g_status"][g]
            if s_ == S.ONLINE:
                st["g_up"][g] += 1
                st["g_cond"][g] = max(0, st["g_cond"][g] - hid["gen_decay"][g])
                hz = hid["gen_hazard_k"] * (1000 - st["g_cond"][g]) ** 2 // 10000
                if uniform(0, 999999, sc["seed"], S_GEN_FAIL, g, t) < hz:
                    self._force_out(g, hid["gen_out_len"][g])
            elif s_ == S.STARTING:
                st["g_timer"][g] -= 1
                if st["g_timer"][g] <= 0:
                    st["g_status"][g] = S.ONLINE
                    st["g_timer"][g] = 0
                    st["g_up"][g] = 0
                    st["g_p"][g] = gens[g]["pmin"]
            elif s_ == S.OFF:
                st["g_down"][g] += 1
            elif s_ in (S.MAINT, S.FORCED):
                st["g_timer"][g] -= 1
                if st["g_timer"][g] <= 0:
                    if s_ == S.MAINT:
                        st["g_cond"][g] = 1000
                    st["g_status"][g] = S.OFF
                    st["g_timer"][g] = 0
                    st["g_down"][g] = gens[g]["min_down"]
        for l in thermal_trip:
            st["l_damaged"][l] = True
            st["l_over"][l] = 0
            tripped[l] = 1
        for l in range(S.N_LINE):
            if st["l_damaged"][l] or st["l_opened"][l]:
                continue
            area = pub["buses"][lines[l]["fr"]]["area"]
            heat = hazard_heat_pm(sc, area, t)
            if heat > 1000:
                st["l_health"][l] = max(0, st["l_health"][l] - 1)
            load_pm = abs(line_flow[l]) * 1000 // lines[l]["cap"]
            hz = (hid["line_hazard_ppm"] * heat // 1000 * (2000 - st["l_health"][l]) // 1000
                  * (1000 + 5 * max(0, load_pm - 800)) // 1000)
            if uniform(0, 999999, sc["seed"], S_LINE_FAIL, l, t) < hz:
                st["l_damaged"][l] = True
                st["l_over"][l] = 0
                tripped[l] = 1
        for l in range(S.N_LINE):
            if st["l_damaged"][l]:
                st["l_flow"][l] = 0
        # fuel deliveries
        keep = []
        for o in st["pending"]:
            if o["due"] <= t:
                g = o["gen"]
                st["g_fuel"][g] = min(gens[g]["fuel_cap"], st["g_fuel"][g] + o["mwh"])
            else:
                keep.append(o)
        st["pending"] = keep

        # ---- 9. termination & scoring
        total_d = sum(demand)
        if total_d > 0 and unserved * 1000 >= S.COLLAPSE_PM * total_d:
            st["collapse"] += 1
        else:
            st["collapse"] = 0
        reason = None
        terminated = truncated = False
        if st["collapse"] >= S.COLLAPSE_STEPS:
            reason = "collapse"
            comp["term_penalty"] = S.termination_penalty(t)
            terminated = True
        elif t + 1 == S.T:
            reason = "horizon"
            truncated = True
            over_t = st["emis_kg"] // 1000 - pub["emis_cap_t"]
            comp["emissions"] = max(0, over_t) * S.EMIS_PENALTY
            tv = 0
            for g in range(S.N_GEN):
                ty = gens[g]["type"]
                if ty in S.FUELED:
                    price = S.COAL_PRICE if ty == S.COAL else S.OIL_PRICE
                    inv = st["g_fuel"][g] + sum(o["mwh"] for o in st["pending"] if o["gen"] == g)
                    tv += inv * price * S.FUEL_RESALE_PM // 1000
            comp["terminal_value"] = tv
        cost = sum(comp[k] for k in S.REWARD_COMPONENTS if k not in ("term_penalty", "terminal_value"))
        reward = -cost - comp["term_penalty"] + comp["terminal_value"]
        st["cost"] += cost
        st["score"] += reward
        st["t"] = t + 1
        if reason:
            st["done"] = True
            st["reason"] = reason

        rec = dict(t=t, action=text, valid=valid, reward=reward, components=dict(comp),
                   state=self._state_view())
        self._chain = chain(self._chain, rec)
        self._log.append(dict(t=t, action=text, valid=valid, errors=errs, reward=reward,
                              components=dict(comp), chain=self._chain,
                              metrics=dict(unserved=unserved, shed=sum(shed_cmd),
                                           demand=total_d, rounds=rounds,
                                           islands=len(isl), tripped=sum(tripped))))
        self._last = dict(inspected={l: st["l_health"][l] for l in inspected}, unserved=unserved,
                          shed=sum(shed_cmd), rounds=rounds, islands=len(isl), tripped=tripped)
        info = dict(t=t, valid=valid, errors=errs, components=dict(comp), reason=reason,
                    unserved=unserved, shed=sum(shed_cmd), cascade_rounds=rounds,
                    islands=len(isl), tripped=[l for l in range(S.N_LINE) if tripped[l]])
        return self._observe(), reward, terminated, truncated, info

    def _force_out(self, g, duration):
        st = self._st
        st["g_status"][g] = S.FORCED
        st["g_timer"][g] = duration
        st["g_p"][g] = 0

    def _in_scope(self, l, scope):
        line = self._sc["public"]["lines"][l]
        if scope == -1:
            return True
        if scope == -2:
            return line["kind"] == "tie"
        buses = self._sc["public"]["buses"]
        return buses[line["fr"]]["area"] == scope or buses[line["to"]]["area"] == scope

    def _solve(self, isl, p_disp, pmax, stor, load):
        """Island balancing (storage, primary response, UFLS / curtailment)
        followed by exact DC power flow per island."""
        sc = self._sc
        gens = sc["public"]["gens"]
        st = self._st
        bus_of_gen = [g["bus"] for g in gens]
        bat_bus = [b["bus"] for b in sc["public"]["bats"]]
        out_p = [0] * S.N_GEN
        out_s = [0] * S.N_BAT
        ufls = [0] * S.N_BUS
        flows = {}
        for buses, lids in isl:
            bset = set(buses)
            G = [g for g in range(S.N_GEN) if bus_of_gen[g] in bset and st["g_status"][g] == S.ONLINE]
            B = [i for i in range(S.N_BAT) if bat_bus[i] in bset]
            P = {g: p_disp[g] for g in G}
            Sx = {i: (stor[i] if G else 0) for i in B}
            L = {b: load[b] for b in buses}
            delta = sum(P.values()) + sum(Sx.values()) - sum(L.values())
            if delta < 0:
                need = -delta
                ch = [i for i in B if Sx[i] < 0]
                r1 = min(need, sum(-Sx[i] for i in ch))
                for i, sh in zip(ch, alloc(r1, [-Sx[i] for i in ch])):
                    Sx[i] += sh
                need -= r1
                disp = [g for g in G if gens[g]["type"] != S.WIND]
                hr = [max(0, pmax[g] - P[g]) for g in disp]
                r2 = min(need, sum(hr))
                for g, sh in zip(disp, alloc(r2, hr)):
                    P[g] += sh
                need -= r2
                if need:
                    for b, sh in zip(buses, alloc(need, [L[b] for b in buses])):
                        ufls[b] += sh
                        L[b] -= sh
            elif delta > 0:
                ex = delta
                for stage in (0, 1, 2):
                    if not ex:
                        break
                    if stage == 0:
                        ids = [g for g in G if gens[g]["type"] == S.WIND]
                        room = [P[g] for g in ids]
                    elif stage == 1:
                        ids = [g for g in G if gens[g]["type"] != S.WIND]
                        room = [max(0, P[g] - gens[g]["pmin"]) for g in ids]
                    else:
                        ids = [g for g in G if gens[g]["type"] != S.WIND]
                        room = [P[g] for g in ids]
                    r = min(ex, sum(room))
                    for g, sh in zip(ids, alloc(r, room)):
                        P[g] -= sh
                    ex -= r
                if ex:
                    dis = [i for i in B if Sx[i] > 0]
                    r = min(ex, sum(Sx[i] for i in dis))
                    for i, sh in zip(dis, alloc(r, [Sx[i] for i in dis])):
                        Sx[i] -= sh
                    ex -= r
            inj = {b: -L[b] for b in buses}
            for g, v in P.items():
                inj[bus_of_gen[g]] += v
                out_p[g] = v
            for i, v in Sx.items():
                inj[bat_bus[i]] += v
                out_s[i] = v
            solver = solver_for(self._topo, buses, lids, self._lines)
            flows.update(solver.flows(inj))
        return out_p, out_s, ufls, flows

    # ========================================================= observation
    def _observe(self):
        st, sc = self._st, self._sc
        pub, hid = sc["public"], sc["hidden"]
        tau = st["t"]
        lines, gens = pub["lines"], pub["gens"]
        flow_meas, flow_valid = [], []
        for l in range(S.N_LINE):
            if not pub["metered"][l] or st["l_damaged"][l] or st["l_opened"][l]:
                flow_meas.append(0)
                flow_valid.append(0 if not pub["metered"][l] else 1)
                continue
            stale = any(e["line"] == l and tau >= e["start"] for e in hid["sensor_stale"])
            if stale and self._meter_hold[l] is not None:
                flow_meas.append(self._meter_hold[l])
                flow_valid.append(1)
                continue
            f = st["l_flow"][l]
            m = f + f * noise(hid["sensor_noise_pm"], sc["seed"], S_SENSOR, l, tau) // 1000 \
                + noise(4, sc["seed"], S_SENSOR, 100 + l, tau)
            for e in hid["sensor_spoof"]:
                if e["line"] == l and tau >= e["start"]:
                    m = m * (1000 + e["bias_pm"]) // 1000
            self._meter_hold[l] = m
            flow_meas.append(m)
            flow_valid.append(1)
        fc = []
        for a in range(S.N_AREAS):
            row = []
            for h in range(S.FORECAST_H):
                tt = tau + h
                if tt >= S.T:
                    row.append(0)
                    continue
                dv = self.demand(tt)
                true_a = sum(dv[b] for b in range(S.N_BUS) if pub["buses"][b]["area"] == a)
                err = noise(hid["forecast_err_scale"] * (6 + h) // 6, sc["seed"], S_FORECAST, a, tau, h)
                row.append(max(0, true_a * (1000 + hid["forecast_bias_pm"] + err) // 1000))
            fc.append(row)
        wf = []
        for g in sorted(self._wind, key=self._wind.get):
            w = self._wind[g]
            row = []
            for h in range(S.FORECAST_H):
                tt = tau + h
                if tt >= S.T:
                    row.append(0)
                    continue
                cf = self._cf(w, tt) + noise(30 + 8 * h, sc["seed"], S_FORECAST, 100 + w, tau, h)
                row.append(gens[g]["cap"] * min(1000, max(0, cf)) // 1000)
            wf.append(row)
        lo_hi = [self.gen_bounds(g) for g in range(S.N_GEN)]
        bb = [self.bat_bounds(i) for i in range(S.N_BAT)] if tau < S.T else [(0, 0)] * S.N_BAT
        status = []
        for l in range(S.N_LINE):
            status.append(S.LINE_DAMAGED if st["l_damaged"][l] else (S.LINE_OPEN if st["l_opened"][l] else S.LINE_IN))
        health = [-1] * S.N_LINE
        for l, h in self._last["inspected"].items():
            health[l] = h
        pend = [0] * S.N_GEN
        for o in st["pending"]:
            pend[o["gen"]] += o["mwh"]
        return dict(
            t=tau, hour=tau % 24, day=min(tau, S.T - 1) // 24,
            bus_load=[self._meas_load(b, tau) for b in range(S.N_BUS)],
            area_forecast=fc, line_status=status, line_flow=flow_meas,
            line_flow_valid=flow_valid, line_overload=list(st["l_over"]),
            line_repair=list(st["l_repair"]), line_health=health,
            line_tripped=list(self._last["tripped"]),
            gen_status=list(st["g_status"]), gen_output=list(st["g_p"]),
            gen_timer=list(st["g_timer"]), gen_up=list(st["g_up"]),
            gen_down=[min(x, 10 ** 4) for x in st["g_down"]],
            gen_fuel=[st["g_fuel"][g] if gens[g]["type"] in S.FUELED + (S.HYDRO,) else -1
                      for g in range(S.N_GEN)],
            gen_lo=[x[0] for x in lo_hi], gen_hi=[x[1] for x in lo_hi],
            gen_can_start=[1 if (tau < S.T and self.can_start(g)) else 0 for g in range(S.N_GEN)],
            gen_can_stop=[1 if (tau < S.T and self.can_stop(g)) else 0 for g in range(S.N_GEN)],
            gen_indicator=[st["g_cond"][g] + noise(hid["indicator_noise"], sc["seed"], S_INDICATOR, g, tau)
                           for g in range(S.N_GEN)],
            wind_forecast=wf, bat_soc=list(st["soc"]),
            bat_lo=[x[0] for x in bb], bat_hi=[x[1] for x in bb],
            crews_available=self.crews_free() if tau < S.T else 0, pending_fuel=pend,
            gas_price=gas_price(sc, tau), emissions_t=st["emis_kg"] // 1000,
            cost_so_far=st["cost"], unserved_last=self._last["unserved"],
            shed_last=self._last["shed"], cascade_rounds_last=self._last["rounds"],
            islands=self._last["islands"], collapse_count=min(st["collapse"], S.COLLAPSE_STEPS),
        )

    def _state_view(self):
        st = self._st
        return dict(
            t=st["t"], g_status=list(st["g_status"]), g_timer=list(st["g_timer"]),
            g_up=list(st["g_up"]), g_down=list(st["g_down"]), g_p=list(st["g_p"]),
            g_cond=list(st["g_cond"]), g_fuel=list(st["g_fuel"]),
            l_damaged=list(st["l_damaged"]), l_opened=list(st["l_opened"]),
            l_repair=list(st["l_repair"]), l_over=list(st["l_over"]),
            l_health=list(st["l_health"]), l_flow=list(st["l_flow"]),
            soc=list(st["soc"]), crews=[dict(c) for c in st["crews"]],
            pending=[dict(o) for o in st["pending"]], attacks_used=list(st["attacks_used"]),
            emis_kg=st["emis_kg"], collapse=st["collapse"], cost=st["cost"],
            score=st["score"], done=st["done"], reason=st["reason"],
        )


def to_numpy_obs(obs):
    """Convert a JSON observation to the Gymnasium Dict-space arrays."""
    return {k: np.asarray(v, dtype=np.int64) for k, v in obs.items()}
