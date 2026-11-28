"""Independent oracle for AEGIS-Grid.

Functional re-implementation of docs/ENVIRONMENT.md that shares NO dynamics
code with env.py. Deliberately different algorithms where possible:
  * DC power flow: rational (fractions.Fraction) Gauss-Jordan inverse with the
    HIGHEST-index bus as slack (env: integer Bareiss, lowest-index slack;
    line flows are slack-invariant, so exact methods must agree);
  * islands: union-find (env: depth-first search);
  * rounding: Python's round() on Fractions (banker's rounding);
  * allocation: Fraction-based largest remainder.
Shared trusted base: spec constants, rng, scenario sampler, canonical hashing.

The oracle also keeps independent ledgers for invariant checking.
"""

import copy
from fractions import Fraction

from . import spec as P
from .canon import chain, decode_action, sha256_hex
from .rng import (S_DEMAND, S_GEN_FAIL, S_LINE_FAIL, S_WIND, noise, uniform)
from .scenario import sample_scenario, scenario_commitment, validate_scenario


# ------------------------------------------------------------- exogenous
def _on(evts, t):
    return [e for e in evts if e["start"] <= t < e["end"]]


class World:
    """Immutable episode context with memoized exogenous series."""

    def __init__(self, sc):
        validate_scenario(sc)
        self.sc = copy.deepcopy(sc)
        self.pub, self.hid, self.init = self.sc["public"], self.sc["hidden"], self.sc["init"]
        self.seed = self.sc["seed"]
        self.gens, self.lines, self.buses = self.pub["gens"], self.pub["lines"], self.pub["buses"]
        self.bats = self.pub["bats"]
        self.wsum = sum(b["load_w"] for b in self.buses)
        self.wind_k, self.hydro_k = {}, {}
        for g in self.gens:
            if g["type"] == P.WIND:
                self.wind_k[g["id"]] = len(self.wind_k)
            if g["type"] == P.HYDRO:
                self.hydro_k[g["id"]] = len(self.hydro_k)
        self._d = {}
        self._inv = {}

    def demand_vec(self, t):
        if t not in self._d:
            self._d[t] = [self._bus_demand(b, t) for b in range(P.N_BUS)]
        return self._d[t]

    def _mult(self, events, area, t, key):
        m = 1000
        for e in _on(events, t):
            if e["area"] == -1 or e["area"] == area:
                m = m * e[key] // 1000
        return m

    def _bus_demand(self, b, t):
        bus = self.buses[b]
        h = self.hid
        x = self.pub["peak_nominal"] * h["peak_pm"] // 1000 * bus["load_w"] // self.wsum
        x = x * P.DAILY_PROFILE[t % 24] // 1000 * P.WEEKDAY_PM[(t // 24) % 7] // 1000
        x = x * (1000 + noise(h["area_weather_scale"], self.seed, S_DEMAND, bus["area"], t // 24)) // 1000
        x = x * self._mult(h["heat"], bus["area"], t, "demand_pm") // 1000
        x = x * (1000 + noise(h["bus_noise"], self.seed, S_DEMAND, 100 + b, t)) // 1000
        return x if x > 0 else 0

    def wind_avail(self, g, t):
        w = self.wind_k[g]
        h = self.hid
        cf = h["wind_base_pm"][w] + noise(h["wind_day_scale"], self.seed, S_WIND, w, t // 24) \
            + noise(80, self.seed, S_WIND, 10 + w, t)
        cf = 0 if cf < 0 else (1000 if cf > 1000 else cf)
        for e in _on(h["wind_events"], t):
            cf = cf * e["factor_pm"] // 1000
        return self.gens[g]["cap"] * cf // 1000

    def gas_limit(self, t):
        cap = 0
        for g in self.gens:
            if g["type"] == P.GAS:
                cap += g["cap"]
        for e in _on(self.hid["gas_cap"], t):
            cap = cap * e["cap_pm"] // 1000
        return cap

    def crew_cap(self, t):
        c = P.N_CREW
        for e in _on(self.hid["crew_limit"], t):
            c = e["crews"] if e["crews"] < c else c
        return c

    def bat_dead(self, i, t):
        for e in self.hid["battery_fail"]:
            if e["bat"] == i and t >= e["start"]:
                return True
        return False

    def extra_delay(self, t):
        best = 0
        for e in self.hid["fuel_disruptions"]:
            if e["start"] <= t < e["end"] and e["extra_delay"] > best:
                best = e["extra_delay"]
        return best

    def heat_hazard(self, area, t):
        return self._mult(self.hid["heat"], area, t, "hazard_pm")

    # ------------------------------------------------ exact DC power flow
    def flows(self, buses, line_ids, inj):
        if not line_ids:
            return {}
        key = (buses, line_ids)
        if key not in self._inv:
            self._inv[key] = self._inverse(buses, line_ids)
        order, inv = self._inv[key]
        pvec = [Fraction(inj.get(b, 0)) for b in order]
        theta = {buses[-1]: Fraction(0)}
        for i, b in enumerate(order):
            s = Fraction(0)
            row = inv[i]
            for j, pj in enumerate(pvec):
                if pj:
                    s += row[j] * pj
            theta[b] = s
        out = {}
        for lid in line_ids:
            ln = self.lines[lid]
            out[lid] = round(ln["b"] * (theta[ln["fr"]] - theta[ln["to"]]))
        return out

    def _inverse(self, buses, line_ids):
        order = list(buses[:-1])  # slack = highest index
        pos = {b: i for i, b in enumerate(order)}
        n = len(order)
        A = [[Fraction(0)] * n + [Fraction(int(i == j)) for j in range(n)] for i in range(n)]
        for lid in line_ids:
            ln = self.lines[lid]
            for a_, b_ in ((ln["fr"], ln["to"]), (ln["to"], ln["fr"])):
                if a_ in pos:
                    A[pos[a_]][pos[a_]] += ln["b"]
                    if b_ in pos:
                        A[pos[a_]][pos[b_]] -= ln["b"]
        for c in range(n):
            piv = max(range(c, n), key=lambda r: (A[r][c] != 0, -r))
            A[c], A[piv] = A[piv], A[c]
            pv = A[c][c]
            A[c] = [x / pv for x in A[c]]
            for r in range(n):
                if r != c and A[r][c] != 0:
                    f = A[r][c]
                    A[r] = [x - f * y for x, y in zip(A[r], A[c])]
        return order, [row[n:] for row in A]


def share(total, weights):
    """Largest remainder, Fraction-based (independent of env.alloc)."""
    W = sum(weights)
    if total <= 0 or W <= 0:
        return [0] * len(weights)
    exact = [Fraction(total * w, W) for w in weights]
    base = [int(e) for e in exact]  # floor for non-negative
    left = total - sum(base)
    rank = sorted(range(len(weights)), key=lambda i: (base[i] - exact[i], i))
    for i in rank[:left]:
        base[i] += 1
    return base


def components(n, edges):
    parent = list(range(n))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for _, u, v in edges:
        ru, rv = find(u), find(v)
        if ru != rv:
            parent[max(ru, rv)] = min(ru, rv)
    groups = {}
    for b in range(n):
        groups.setdefault(find(b), []).append(b)
    out = []
    for root in sorted(groups):
        bs = tuple(sorted(groups[root]))
        members = set(bs)
        out.append((bs, tuple(sorted(l for l, u, v in edges if u in members))))
    return out


# ------------------------------------------------------------------ state
def initial_state(w):
    gens = w.gens
    fuel = list(w.init["fuel"])
    for g, k in w.hydro_k.items():
        fuel[g] = w.hid["hydro_budget"][k]
    s = {
        "t": 0,
        "g_status": [P.ONLINE if w.init["online"][g["id"]] else P.OFF for g in gens],
        "g_timer": [0 for _ in gens],
        "g_up": [P.GEN_MIN_UP[g["type"]] for g in gens],
        "g_down": [P.GEN_MIN_DOWN[g["type"]] for g in gens],
        "g_p": [], "g_cond": list(w.hid["gen_cond0"]), "g_fuel": fuel,
        "l_damaged": [False] * P.N_LINE, "l_opened": [False] * P.N_LINE,
        "l_repair": [0] * P.N_LINE, "l_over": [0] * P.N_LINE,
        "l_health": list(w.hid["line_health0"]), "l_flow": [0] * P.N_LINE,
        "soc": list(w.init["soc"]), "crews": [], "pending": [],
        "attacks_used": [False for _ in w.hid["line_attacks"]],
        "emis_kg": 0, "collapse": 0, "cost": 0, "score": 0, "done": False, "reason": None,
    }
    for g in gens:
        on = s["g_status"][g["id"]] == P.ONLINE
        s["g_p"].append(((g["pmin"] + g["cap"]) // 2 if g["type"] != P.WIND else 0) if on else 0)
    return s


# ------------------------------------------------------------- validation
def _ints(v, n):
    return type(v) is list and len(v) == n and all(type(x) is int for x in v)


def bounds(w, s, g):
    gen = w.gens[g]
    if s["g_status"][g] != P.ONLINE:
        return (0, 0)
    if gen["type"] == P.WIND:
        return (0, gen["cap"])
    hi = gen["cap"] if s["g_p"][g] + gen["ramp"] > gen["cap"] else s["g_p"][g] + gen["ramp"]
    lo = gen["pmin"] if gen["pmin"] > s["g_p"][g] - gen["ramp"] else s["g_p"][g] - gen["ramp"]
    return (lo if lo < hi else hi, hi)


def startable(w, s, g):
    gen = w.gens[g]
    if s["g_status"][g] != P.OFF:
        return False
    if s["g_down"][g] < gen["min_down"]:
        return False
    return not (gen["type"] in (P.COAL, P.PEAKER, P.HYDRO) and s["g_fuel"][g] <= 0)


def stoppable(w, s, g):
    st = s["g_status"][g]
    return st == P.STARTING or (st == P.ONLINE and s["g_up"][g] >= w.gens[g]["min_up"])


def bat_range(w, s, i):
    if w.bat_dead(i, s["t"]):
        return (0, 0)
    b = w.bats[i]
    up = b["pmax"] if b["pmax"] < s["soc"][i] else s["soc"][i]
    room = (b["emax"] - s["soc"][i]) * 1000 // P.BAT_EFF_PM
    return (-(b["pmax"] if b["pmax"] < room else room), up)


def check(w, s, a):
    if type(a) is not dict:
        return None, ["E_NOT_DICT"]
    E = set()
    allowed = {"dispatch", "commit", "storage", "shed", "switch", "crew", "fuel"}
    if not set(a.keys()) <= allowed:
        E.add("E_UNKNOWN_KEY")
    act = {"dispatch": None, "commit": [0] * P.N_GEN, "storage": [0] * P.N_BAT,
           "shed": [0] * P.N_BUS, "switch": [0] * P.N_LINE, "crew": [], "fuel": [0] * P.N_GEN}
    sizes = {"dispatch": P.N_GEN, "commit": P.N_GEN, "storage": P.N_BAT, "shed": P.N_BUS,
             "switch": P.N_LINE, "fuel": P.N_GEN}

    def grab(k):
        v = a[k]
        if not (type(v) is list and len(v) == sizes[k]):
            E.add("E_SHAPE_" + k.upper())
            return None
        if not _ints(v, sizes[k]):
            E.add("E_TYPE_" + k.upper())
            return None
        return v

    if "commit" in a:
        v = grab("commit")
        if v is not None:
            for g in range(P.N_GEN):
                if v[g] not in (0, 1, 2):
                    E.add("E_COMMIT_CODE")
                elif v[g] == 1 and not startable(w, s, g):
                    E.add("E_COMMIT_START")
                elif v[g] == 2 and not stoppable(w, s, g):
                    E.add("E_COMMIT_STOP")
            act["commit"] = v
    if "dispatch" in a:
        v = grab("dispatch")
        if v is not None:
            for g in range(P.N_GEN):
                lo, hi = (0, 0) if act["commit"][g] == 2 else bounds(w, s, g)
                if v[g] < lo or v[g] > hi:
                    E.add("E_DISPATCH_BOUNDS")
            act["dispatch"] = v
    else:
        E.add("E_MISSING_DISPATCH")
    if "storage" in a:
        v = grab("storage")
        if v is not None:
            for i in range(P.N_BAT):
                lo, hi = bat_range(w, s, i)
                if not (lo <= v[i] <= hi):
                    E.add("E_STORAGE_BOUNDS")
            act["storage"] = v
    if "shed" in a:
        v = grab("shed")
        if v is not None:
            meas = w.demand_vec(s["t"] - 1) if s["t"] > 0 else [0] * P.N_BUS
            for b in range(P.N_BUS):
                if v[b] < 0 or v[b] > meas[b]:
                    E.add("E_SHED_BOUNDS")
            act["shed"] = v
    if "switch" in a:
        v = grab("switch")
        if v is not None:
            for l in range(P.N_LINE):
                if v[l] not in (0, 1, 2):
                    E.add("E_SWITCH_CODE")
                elif v[l] == 1 and (s["l_damaged"][l] or s["l_opened"][l]):
                    E.add("E_SWITCH_OPEN")
                elif v[l] == 2 and (s["l_damaged"][l] or not s["l_opened"][l]):
                    E.add("E_SWITCH_CLOSE")
            act["switch"] = v
    if "crew" in a:
        v = a["crew"]
        if type(v) is not list:
            E.add("E_SHAPE_CREW")
        else:
            names = {1: "repair", 2: "maintain", 3: "inspect"}
            todo = []
            for it in v:
                if not (type(it) is list and len(it) == 2 and _ints(it, 2)):
                    E.add("E_CREW_TASK")
                elif it[0] == 0:
                    pass
                elif it[0] not in names:
                    E.add("E_CREW_TASK")
                else:
                    todo.append((names[it[0]], it[1]))
            free = w.crew_cap(s["t"]) - len(s["crews"])
            if len(todo) > (free if free > 0 else 0):
                E.add("E_CREW_COUNT")
            active = [(c["kind"], c["target"]) for c in s["crews"]]
            prior = []
            for kind, tg in todo:
                if (kind, tg) in prior or (kind, tg) in active:
                    E.add("E_CREW_DUP")
                prior.append((kind, tg))
                if kind != "maintain":
                    if not (0 <= tg < P.N_LINE):
                        E.add("E_CREW_TARGET")
                    elif kind == "repair" and not s["l_damaged"][tg]:
                        E.add("E_REPAIR_NOT_DAMAGED")
                else:
                    if not (0 <= tg < P.N_GEN):
                        E.add("E_CREW_TARGET")
                    elif s["g_status"][tg] != P.OFF or act["commit"][tg] == 1:
                        E.add("E_MAINTAIN_NOT_OFF")
            act["crew"] = [[k, tg] for k, tg in todo]
    if "fuel" in a:
        v = grab("fuel")
        if v is not None:
            for g in range(P.N_GEN):
                x = v[g]
                if x == 0:
                    continue
                gen = w.gens[g]
                if gen["type"] not in (P.COAL, P.PEAKER):
                    E.add("E_FUEL_TYPE")
                elif x < 0 or x > P.FUEL_ORDER_MAX:
                    E.add("E_FUEL_BOUNDS")
                else:
                    queued = 0
                    for o in s["pending"]:
                        if o["gen"] == g:
                            queued += o["mwh"]
                    if s["g_fuel"][g] + queued + x > gen["fuel_cap"]:
                        E.add("E_FUEL_CAPACITY")
            act["fuel"] = v
    return (None, sorted(E)) if E else (act, [])


def hold(w, s):
    disp = []
    for g in range(P.N_GEN):
        lo, hi = bounds(w, s, g)
        disp.append(lo if s["g_p"][g] < lo else (hi if s["g_p"][g] > hi else s["g_p"][g]))
    return {"dispatch": disp, "commit": [0] * P.N_GEN, "storage": [0] * P.N_BAT,
            "shed": [0] * P.N_BUS, "switch": [0] * P.N_LINE, "crew": [], "fuel": [0] * P.N_GEN}


# -------------------------------------------------------------- transition
def _scope_ok(w, lid, scope):
    ln = w.lines[lid]
    if scope == -1:
        return True
    if scope == -2:
        return ln["kind"] == "tie"
    return w.buses[ln["fr"]]["area"] == scope or w.buses[ln["to"]]["area"] == scope


def _outage(s, g, dur):
    s["g_status"][g], s["g_timer"][g], s["g_p"][g] = P.FORCED, dur, 0


def _balance(w, s, isl, p0, cap, stor0, load0):
    gens = w.gens
    p = [0] * P.N_GEN
    sx = [0] * P.N_BAT
    uf = [0] * P.N_BUS
    fl = {}
    for buses, lids in isl:
        members = set(buses)
        G = [g for g in range(P.N_GEN) if gens[g]["bus"] in members and s["g_status"][g] == P.ONLINE]
        Bt = [i for i in range(P.N_BAT) if w.bats[i]["bus"] in members]
        pg = {g: p0[g] for g in G}
        sb = {i: (stor0[i] if G else 0) for i in Bt}
        ld = {b: load0[b] for b in buses}
        net = sum(pg.values()) + sum(sb.values()) - sum(ld.values())
        if net < 0:
            gap = -net
            charging = [i for i in Bt if sb[i] < 0]
            take = min(gap, sum(-sb[i] for i in charging))
            for i, x in zip(charging, share(take, [-sb[i] for i in charging])):
                sb[i] += x
            gap -= take
            firm = [g for g in G if gens[g]["type"] != P.WIND]
            head = [cap[g] - pg[g] if cap[g] > pg[g] else 0 for g in firm]
            take = min(gap, sum(head))
            for g, x in zip(firm, share(take, head)):
                pg[g] += x
            gap -= take
            if gap > 0:
                for b, x in zip(buses, share(gap, [ld[b] for b in buses])):
                    uf[b] += x
                    ld[b] -= x
        elif net > 0:
            spill = net
            wind = [g for g in G if gens[g]["type"] == P.WIND]
            firm = [g for g in G if gens[g]["type"] != P.WIND]
            for ids, room in ((wind, [pg[g] for g in wind]),
                              (firm, None), (firm, "zero")):
                if spill == 0:
                    break
                if room is None:
                    room = [pg[g] - gens[g]["pmin"] if pg[g] > gens[g]["pmin"] else 0 for g in ids]
                elif room == "zero":
                    room = [pg[g] for g in ids]
                take = min(spill, sum(room))
                for g, x in zip(ids, share(take, room)):
                    pg[g] -= x
                spill -= take
            if spill > 0:
                dis = [i for i in Bt if sb[i] > 0]
                take = min(spill, sum(sb[i] for i in dis))
                for i, x in zip(dis, share(take, [sb[i] for i in dis])):
                    sb[i] -= x
        inj = {b: -ld[b] for b in buses}
        for g, v in pg.items():
            inj[gens[g]["bus"]] += v
            p[g] = v
        for i, v in sb.items():
            inj[w.bats[i]["bus"]] += v
            sx[i] = v
        fl.update(w.flows(buses, lids, inj))
    return p, sx, uf, fl


def transition(w, s0, text):
    s = copy.deepcopy(s0)
    t = s["t"]
    gens, lines, hid = w.gens, w.lines, w.hid
    act, errs = (None, ["E_UNENCODABLE"]) if text is None else check(w, s, decode_action(text))
    ok = not errs
    if not ok:
        act = hold(w, s)
    c = {k: 0 for k in P.REWARD_COMPONENTS}
    if not ok:
        c["invalid"] = P.INVALID_PENALTY
    trip = set()
    # adversary
    for e in hid["forced_trips"]:
        if e["t"] != t:
            continue
        if e["kind"] == "line":
            if not s["l_damaged"][e["id"]]:
                s["l_damaged"][e["id"]] = True
                trip.add(e["id"])
        elif s["g_status"][e["id"]] in (P.ONLINE, P.STARTING, P.OFF):
            _outage(s, e["id"], e["duration"])
    for e in hid["gen_attacks"]:
        if e["t"] == t:
            live = [g for g in range(P.N_GEN) if s["g_status"][g] == P.ONLINE]
            if live:
                best = live[0]
                for g in live[1:]:
                    if s["g_p"][g] > s["g_p"][best]:
                        best = g
                _outage(s, best, e["duration"])
    for k, e in enumerate(hid["line_attacks"]):
        if s["attacks_used"][k] or t < e["tmin"]:
            continue
        pool = [l for l in range(P.N_LINE) if not (s["l_damaged"][l] or s["l_opened"][l])
                and _scope_ok(w, l, e["scope"])]
        if not pool:
            continue
        best, best_load = None, -1
        for l in pool:
            ld = abs(s["l_flow"][l]) * 1000 // lines[l]["cap"]
            if ld > best_load:
                best, best_load = l, ld
        if best_load >= e["theta_pm"] or t >= e["tforce"]:
            s["l_damaged"][best] = True
            trip.add(best)
            s["attacks_used"][k] = True
    # operator decisions
    for g in range(P.N_GEN):
        cmd = act["commit"][g]
        if cmd == 1 and s["g_status"][g] == P.OFF:
            s["g_status"][g], s["g_timer"][g] = P.STARTING, gens[g]["startup_t"]
            c["startup"] += gens[g]["startup_cost"]
        elif cmd == 2 and s["g_status"][g] in (P.ONLINE, P.STARTING):
            s["g_status"][g], s["g_timer"][g], s["g_down"][g] = P.OFF, 0, 0
    looked = []
    for kind, tg in act["crew"]:
        if kind == "repair":
            if s["l_damaged"][tg]:
                n = lines[tg]["repair_steps"]
                s["l_repair"][tg] = n
                s["crews"].append({"kind": kind, "target": tg, "left": n})
        elif kind == "maintain":
            if s["g_status"][tg] == P.OFF:
                s["g_status"][tg], s["g_timer"][tg] = P.MAINT, P.MAINT_STEPS
                s["crews"].append({"kind": kind, "target": tg, "left": P.MAINT_STEPS})
        else:
            s["crews"].append({"kind": kind, "target": tg, "left": P.INSPECT_STEPS})
            looked.append(tg)
    for l in range(P.N_LINE):
        if act["switch"][l] == 1:
            s["l_opened"][l] = True
        elif act["switch"][l] == 2:
            s["l_opened"][l] = False
    for g in range(P.N_GEN):
        q = act["fuel"][g]
        if q:
            coal = gens[g]["type"] == P.COAL
            c["fuel_purchase"] += q * (P.COAL_PRICE if coal else P.OIL_PRICE)
            s["pending"].append({"gen": g, "mwh": q,
                                 "due": t + P.FUEL_LEAD[gens[g]["type"]] + w.extra_delay(t)})
    dem = w.demand_vec(t)
    shed = [min(act["shed"][b], dem[b]) for b in range(P.N_BUS)]
    load = [dem[b] - shed[b] for b in range(P.N_BUS)]
    cap = [0] * P.N_GEN
    p0 = [0] * P.N_GEN
    for g in range(P.N_GEN):
        if s["g_status"][g] != P.ONLINE:
            continue
        ty = gens[g]["type"]
        lim = gens[g]["cap"]
        if ty == P.WIND:
            lim = min(lim, w.wind_avail(g, t))
        elif ty in (P.COAL, P.PEAKER, P.HYDRO):
            lim = min(lim, s["g_fuel"][g])
        cap[g] = lim
        p0[g] = min(act["dispatch"][g], lim)
    gas_on = [g for g in range(P.N_GEN) if gens[g]["type"] == P.GAS and s["g_status"][g] == P.ONLINE]
    gsum, glim = sum(p0[g] for g in gas_on), w.gas_limit(t)
    if gsum > glim:
        for g, x in zip(gas_on, share(gsum - glim, [p0[g] for g in gas_on])):
            p0[g] -= x
    if gsum >= glim:
        for g in gas_on:
            cap[g] = p0[g]
    stor = [0 if w.bat_dead(i, t) else act["storage"][i] for i in range(P.N_BAT)]
    rounds = 0
    while True:
        edges = [(l, lines[l]["fr"], lines[l]["to"]) for l in range(P.N_LINE)
                 if not s["l_damaged"][l] and not s["l_opened"][l]]
        isl = components(P.N_BUS, edges)
        pout, sout, uf, fl = _balance(w, s, isl, p0, cap, stor, load)
        bad = sorted(l for l, f in fl.items() if 1000 * abs(f) > P.TRIP_INSTANT_PM * lines[l]["cap"])
        if not bad or rounds >= P.MAX_CASCADE_ROUNDS:
            break
        for l in bad:
            s["l_damaged"][l] = True
            trip.add(l)
        rounds += 1
    newflow = [fl.get(l, 0) for l in range(P.N_LINE)]
    late = []
    for l in range(P.N_LINE):
        if s["l_damaged"][l] or s["l_opened"][l]:
            s["l_over"][l] = 0
        elif abs(newflow[l]) > lines[l]["cap"]:
            s["l_over"][l] += 1
            excess_pm = abs(newflow[l]) * 1000 // lines[l]["cap"] - 1000
            s["l_health"][l] = max(0, s["l_health"][l] - excess_pm // 5)
            if s["l_over"][l] >= P.OVERLOAD_TRIP_STEPS:
                late.append(l)
        else:
            s["l_over"][l] = 0
    s["l_flow"] = newflow
    price = w.pub["gas_price_daily"][min(t, P.T - 1) // 24]
    for g in range(P.N_GEN):
        q, gen = pout[g], gens[g]
        if gen["type"] == P.GAS:
            c["gas_fuel"] += q * price * gen["gas_rate_pm"] // 1000
        if gen["type"] in (P.COAL, P.PEAKER, P.HYDRO):
            s["g_fuel"][g] -= q
        c["om"] += q * gen["om"]
        s["emis_kg"] += q * gen["emis"]
    s["g_p"] = list(pout)  # copy: later startup completion must not alias the ledger
    for i in range(P.N_BAT):
        if sout[i] > 0:
            s["soc"][i] -= sout[i]
        elif sout[i] < 0:
            s["soc"][i] += (-sout[i]) * P.BAT_EFF_PM // 1000
    unserved = sum(uf)
    c["unserved"] = unserved * P.VOLL
    c["shed"] = sum(shed) * P.SHED_COST
    c["crew"] = P.CREW_COST * len(s["crews"])
    remaining = []
    for job in s["crews"]:
        job["left"] -= 1
        if job["kind"] == "repair":
            tg = job["target"]
            s["l_repair"][tg] = job["left"]
            if job["left"] == 0:
                s["l_damaged"][tg], s["l_opened"][tg] = False, True
                s["l_health"][tg] = s["l_health"][tg] if s["l_health"][tg] > 800 else 800
        if job["left"] > 0:
            remaining.append(job)
    s["crews"] = remaining
    for g in range(P.N_GEN):
        st = s["g_status"][g]
        if st == P.ONLINE:
            s["g_up"][g] += 1
            s["g_cond"][g] = max(0, s["g_cond"][g] - hid["gen_decay"][g])
            haz = hid["gen_hazard_k"] * (1000 - s["g_cond"][g]) ** 2 // 10000
            if uniform(0, 999999, w.seed, S_GEN_FAIL, g, t) < haz:
                _outage(s, g, hid["gen_out_len"][g])
        elif st == P.STARTING:
            s["g_timer"][g] -= 1
            if s["g_timer"][g] <= 0:
                s["g_status"][g], s["g_timer"][g], s["g_up"][g] = P.ONLINE, 0, 0
                s["g_p"][g] = gens[g]["pmin"]
        elif st == P.OFF:
            s["g_down"][g] += 1
        else:
            s["g_timer"][g] -= 1
            if s["g_timer"][g] <= 0:
                if st == P.MAINT:
                    s["g_cond"][g] = 1000
                s["g_status"][g], s["g_timer"][g] = P.OFF, 0
                s["g_down"][g] = gens[g]["min_down"]
    for l in late:
        s["l_damaged"][l], s["l_over"][l] = True, 0
        trip.add(l)
    for l in range(P.N_LINE):
        if s["l_damaged"][l] or s["l_opened"][l]:
            continue
        hh = w.heat_hazard(w.buses[lines[l]["fr"]]["area"], t)
        if hh > 1000:
            s["l_health"][l] = max(0, s["l_health"][l] - 1)
        lpm = abs(newflow[l]) * 1000 // lines[l]["cap"]
        haz = hid["line_hazard_ppm"] * hh // 1000 * (2000 - s["l_health"][l]) // 1000
        haz = haz * (1000 + 5 * (lpm - 800 if lpm > 800 else 0)) // 1000
        if uniform(0, 999999, w.seed, S_LINE_FAIL, l, t) < haz:
            s["l_damaged"][l], s["l_over"][l] = True, 0
            trip.add(l)
    for l in range(P.N_LINE):
        if s["l_damaged"][l]:
            s["l_flow"][l] = 0
    arriving = [o for o in s["pending"] if o["due"] <= t]
    s["pending"] = [o for o in s["pending"] if o["due"] > t]
    for o in arriving:
        g = o["gen"]
        s["g_fuel"][g] = min(gens[g]["fuel_cap"], s["g_fuel"][g] + o["mwh"])
    total = sum(dem)
    s["collapse"] = s["collapse"] + 1 if (total > 0 and 1000 * unserved >= P.COLLAPSE_PM * total) else 0
    why = None
    if s["collapse"] >= P.COLLAPSE_STEPS:
        why = "collapse"
        c["term_penalty"] = P.TERM_BASE + (P.T - 1 - t) * P.MAX_STEP_LOSS
    elif t == P.T - 1:
        why = "horizon"
        over = s["emis_kg"] // 1000 - w.pub["emis_cap_t"]
        c["emissions"] = over * P.EMIS_PENALTY if over > 0 else 0
        value = 0
        for g in range(P.N_GEN):
            ty = gens[g]["type"]
            if ty in (P.COAL, P.PEAKER):
                unit = P.COAL_PRICE if ty == P.COAL else P.OIL_PRICE
                stock = s["g_fuel"][g] + sum(o["mwh"] for o in s["pending"] if o["gen"] == g)
                value += stock * unit * P.FUEL_RESALE_PM // 1000
        c["terminal_value"] = value
    spent = 0
    for k in P.REWARD_COMPONENTS:
        if k not in ("term_penalty", "terminal_value"):
            spent += c[k]
    reward = c["terminal_value"] - spent - c["term_penalty"]
    s["cost"] += spent
    s["score"] += reward
    s["t"] = t + 1
    if why is not None:
        s["done"], s["reason"] = True, why
    info = {"t": t, "valid": ok, "errors": errs, "reward": reward, "components": c,
            "unserved": unserved, "shed": sum(shed), "demand": total, "rounds": rounds,
            "islands": len(isl), "tripped": len(trip), "reason": why,
            "flows": newflow, "pout": pout, "sout": sout, "uf": uf, "load": load,
            "isl": isl}
    return s, info


def water_ok(info):
    """Island-level power balance (exact): gen + storage = served load."""
    return sum(info["pout"]) + sum(info["sout"]) == sum(info["load"]) - sum(info["uf"])


def replay(actions, seed=None, family="train", scenario=None):
    sc = scenario if scenario is not None else sample_scenario(seed, family)
    w = World(sc)
    s = initial_state(w)
    h = sha256_hex("genesis|" + scenario_commitment(w.sc))
    chains, rewards, comps, steps, fails = [], [], [], [], []
    used = 0
    cash = 0
    for text in actions:
        if s["done"]:
            break
        s2, info = transition(w, s, text)
        used += 1
        cc = info["components"]
        cash += sum(v for k, v in cc.items() if k not in ("term_penalty", "terminal_value"))
        # independent invariants
        if not water_ok(info):
            fails.append((info["t"], "power_balance"))
        if s2["cost"] != cash:
            fails.append((info["t"], "cost_ledger"))
        if any(x < 0 for x in s2["g_fuel"]) or any(x < 0 for x in s2["soc"]):
            fails.append((info["t"], "negative_inventory"))
        if any(s2["soc"][i] > w.bats[i]["emax"] for i in range(P.N_BAT)):
            fails.append((info["t"], "soc_bounds"))
        for g in range(P.N_GEN):
            if info["pout"][g] > w.gens[g]["cap"] or info["pout"][g] < 0:
                fails.append((info["t"], "gen_bounds"))
        if any(x < 0 for x in info["uf"]) or any(info["uf"][b] > info["load"][b] for b in range(P.N_BUS)):
            fails.append((info["t"], "ufls_bounds"))
        if not info["reason"] == "collapse" and info["reward"] - cc["terminal_value"] < -P.MAX_STEP_LOSS:
            fails.append((info["t"], "step_loss_bound"))
        for buses, lids in info["isl"]:
            members = set(buses)
            for l in lids:
                if lines_end_outside(w, l, members):
                    fails.append((info["t"], "island_closure"))
        rec = {"t": info["t"], "action": text, "valid": info["valid"], "reward": info["reward"],
               "components": cc, "state": s2}
        h = chain(h, rec)
        chains.append(h)
        rewards.append(info["reward"])
        comps.append(cc)
        steps.append({k: info[k] for k in ("unserved", "shed", "demand", "rounds", "islands",
                                            "tripped", "valid")})
        s = s2
    return {"complete": s["done"], "actions_used": used,
            "actions_after_end": max(0, len(actions) - used),
            "score": s["score"], "cost": s["cost"], "reason": s["reason"],
            "final_chain": chains[-1] if chains else h, "chains": chains,
            "rewards": rewards, "components": comps, "steps": steps,
            "invariant_failures": fails, "final_state": s,
            "commitment": scenario_commitment(w.sc)}


def lines_end_outside(w, l, members):
    ln = w.lines[l]
    return ln["fr"] not in members or ln["to"] not in members
