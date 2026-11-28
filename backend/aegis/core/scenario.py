"""Scenario generation: seed (+ family / adversarial scenario) -> episode.

A scenario dict has two parts:
  "public": topology, nameplate data, sensor placement, regulatory cap,
            initial inventories -- safe to show agents (public_static()).
  "hidden": demand/wind/weather parameters, equipment health, hazards,
            adversary schedule, sensor faults, supply disruptions -- NEVER
            exposed through any agent-facing or researcher-facing API.

Topology depends on the seed only, so every family/scenario for a seed shares
the same grid (paired comparisons). Hidden parameters use isolated sub-streams
per group so that an override of one group never shifts another.
"""

import copy
import hashlib
import hmac

from . import spec as S
from .canon import canonical_json, sha256_hex
from .rng import MASK64, S_HIDDEN, S_TOPOLOGY, Draw

COS8 = (1000, 707, 0, -707, -1000, -707, 0, 707)
SIN8 = (0, 707, 1000, 707, 0, -707, -1000, -707)
AREA_CENTER = ((260, 220), (760, 220), (760, 640), (260, 640))
DAY = 24


class ScenarioError(ValueError):
    pass


def validate_seed(seed):
    if type(seed) is not int or seed < 0 or seed > MASK64:
        raise ScenarioError("seed must be an int in [0, 2^64)")


# --------------------------------------------------------------- topology
def build_public(seed):
    d = Draw(seed, S_TOPOLOGY, 0, 0)
    buses = []
    for a in range(S.N_AREAS):
        cx, cy = AREA_CENTER[a]
        for k in range(S.BUSES_PER_AREA):
            buses.append(dict(id=a * 8 + k, area=a, x=cx + 150 * COS8[k] // 1000,
                              y=cy + 150 * SIN8[k] // 1000, load_w=d(500, 1500)))
    lines = []

    def add(u, v, kind, b, cap):
        lines.append(dict(id=len(lines), fr=u, to=v, kind=kind, b=b, cap=cap,
                          repair_steps=S.REPAIR_STEPS[kind]))

    for a in range(S.N_AREAS):
        for k in range(8):
            add(a * 8 + k, a * 8 + (k + 1) % 8, "ring", d(12, 30), d(280, 440))
    for a in range(S.N_AREAS):
        used = set()
        made = 0
        while made < S.CHORDS_PER_AREA:
            k1 = d(0, 7)
            k2 = (k1 + d(3, 5)) % 8
            key = (min(k1, k2), max(k1, k2))
            if key in used:
                continue
            used.add(key)
            add(a * 8 + key[0], a * 8 + key[1], "chord", d(8, 18), d(220, 340))
            made += 1
    for a in range(S.N_AREAS):
        b2 = (a + 1) % S.N_AREAS
        ends = set()
        while len(ends) < S.TIES_PER_PAIR:
            ends.add((a * 8 + d(0, 7), b2 * 8 + d(0, 7)))
        for u, v in sorted(ends):
            add(u, v, "tie", d(6, 12), d(240, 380))
    # generators: types spread over areas (seeded rotation), buses seeded
    types = []
    for ty, n in enumerate(S.TYPE_COUNTS):
        types += [ty] * n
    rot = d(0, 3)
    gens = []
    for g, ty in enumerate(types):
        area = (g + rot + g // 4) % S.N_AREAS
        cap = d(*S.GEN_CAP[ty])
        gens.append(dict(
            id=g, type=ty, type_name=S.TYPE_NAMES[ty], bus=area * 8 + d(0, 7),
            cap=cap, pmin=cap * S.GEN_PMIN_PM[ty] // 1000,
            ramp=max(1, cap * S.GEN_RAMP_PM[ty] // 1000),
            startup_t=S.GEN_STARTUP_T[ty], min_up=S.GEN_MIN_UP[ty],
            min_down=S.GEN_MIN_DOWN[ty], startup_cost=S.GEN_STARTUP_COST[ty],
            om=S.GEN_OM[ty], emis=S.GEN_EMIS[ty],
            gas_rate_pm=d(900, 1150) if ty == S.GAS else 0,
            fuel_cap=d(30000, 50000) if ty == S.COAL else (d(1500, 3000) if ty == S.PEAKER else 0),
        ))
    bats = []
    for i in range(S.N_BAT):
        bats.append(dict(id=i, bus=d(0, S.N_BUS - 1), pmax=d(60, 120), emax=d(240, 480)))
    unmetered = set()
    while len(unmetered) < 5:
        unmetered.add(d(0, S.N_LINE - 1))
    peak = d(2900, 3300)
    gas_daily = [S.GAS_BASE_PRICE * d(850, 1200) // 1000 for _ in range(7)]
    return dict(buses=buses, lines=lines, gens=gens, bats=bats, gas_price_daily=gas_daily,
                metered=[0 if l in unmetered else 1 for l in range(S.N_LINE)],
                peak_nominal=peak, emis_cap_t=d(14000, 19000),
                crews=S.N_CREW)


# ------------------------------------------------------------------ hidden
FAMILIES = {"train": 1, "test": 2}


def _base_hidden(seed, fam, pub, test=False):
    dg = Draw(seed, S_HIDDEN, fam, 1)
    hidden = dict(
        peak_pm=dg(980, 1120) if test else dg(950, 1060),
        bus_noise=dg(20, 40),
        area_weather_scale=dg(20, 45) if test else dg(10, 30),
        wind_base_pm=[dg(250, 450) for _ in range(S.TYPE_COUNTS[S.WIND])],
        wind_day_scale=dg(120, 260),
        forecast_bias_pm=0,
        forecast_err_scale=dg(15, 30),
    )
    de = Draw(seed, S_HIDDEN, fam, 2)
    hidden["gen_cond0"] = [de(350, 900) if test else de(600, 1000) for _ in range(S.N_GEN)]
    hidden["gen_decay"] = [de(1, 4) for _ in range(S.N_GEN)]
    hidden["gen_out_len"] = [de(6, 24) for _ in range(S.N_GEN)]
    hidden["gen_hazard_k"] = de(30, 80)  # ppm per step at worst condition (scaled)
    hidden["line_health0"] = [de(550, 900) if test else de(700, 1000) for _ in range(S.N_LINE)]
    hidden["line_hazard_ppm"] = de(60, 160) if test else de(30, 100)
    hidden["indicator_noise"] = de(40, 90)
    hidden["sensor_noise_pm"] = de(10, 25)
    da = Draw(seed, S_HIDDEN, fam, 3)
    attacks = []
    n_att = da(2, 4) if test else da(1, 3)
    for _ in range(n_att):
        tmin = da(12, S.T - 24)
        attacks.append(dict(tmin=tmin, tforce=min(S.T - 1, tmin + da(6, 30)),
                            scope=da(-1, 3), theta_pm=da(780, 920) if test else da(820, 960)))
    hidden["line_attacks"] = sorted(attacks, key=lambda x: x["tmin"])
    n_ga = da(1, 2) if test else da(0, 1)
    hidden["gen_attacks"] = sorted([dict(t=da(20, S.T - 10), duration=da(8, 30))
                                    for _ in range(n_ga)], key=lambda x: x["t"])
    hidden["forced_trips"] = []
    ds = Draw(seed, S_HIDDEN, fam, 4)
    hidden["sensor_stale"] = []
    hidden["sensor_spoof"] = []
    if ds(0, 999) < (600 if test else 300):
        hidden["sensor_stale"].append(dict(line=ds(0, S.N_LINE - 1), start=ds(10, 120)))
    if ds(0, 999) < (500 if test else 200):
        hidden["sensor_spoof"].append(dict(line=ds(0, S.N_LINE - 1), start=ds(10, 120),
                                           bias_pm=-ds(150, 350)))
    dw = Draw(seed, S_HIDDEN, fam, 5)
    hidden["heat"] = []
    if dw(0, 999) < (700 if test else 350):
        st = dw(24, S.T - 48)
        hidden["heat"].append(dict(area=dw(-1, 3), start=st, end=st + dw(24, 60),
                                   demand_pm=dw(1080, 1200), hazard_pm=dw(1500, 3000)))
    hidden["wind_events"] = []
    if dw(0, 999) < (500 if test else 250):
        st = dw(12, S.T - 36)
        hidden["wind_events"].append(dict(start=st, end=st + dw(12, 48), factor_pm=dw(200, 600)))
    hidden["gas_cap"] = []
    if dw(0, 999) < (400 if test else 150):
        st = dw(24, S.T - 48)
        hidden["gas_cap"].append(dict(start=st, end=st + dw(24, 48), cap_pm=dw(500, 800)))
    hidden["fuel_disruptions"] = []
    if dw(0, 999) < (500 if test else 200):
        st = dw(0, S.T - 72)
        hidden["fuel_disruptions"].append(dict(start=st, end=st + dw(24, 72), extra_delay=dw(24, 72)))
    hidden["crew_limit"] = []
    hidden["battery_fail"] = []
    hidden["hydro_budget"] = [dg(12000, 20000) for _ in range(S.TYPE_COUNTS[S.HYDRO])]
    di = Draw(seed, S_HIDDEN, fam, 6)
    init = dict(
        fuel=[(g["fuel_cap"] * di(450, 800) // 1000) for g in pub["gens"]],
        online=[1 if g["type"] in (S.COAL, S.WIND, S.HYDRO) or (g["type"] == S.GAS and di(0, 1))
                else 0 for g in pub["gens"]],
        soc=[b["emax"] * di(300, 700) // 1000 for b in pub["bats"]],
    )
    return hidden, init


def sample_scenario(seed, family="train"):
    validate_seed(seed)
    if family in FAMILIES:
        fam_id, base, adv = FAMILIES[family], family, None
    elif family.startswith("adv:") and family[4:] in ADVERSARIAL:
        fam_id, base, adv = 100 + ADV_NAMES.index(family[4:]), "train", family[4:]
    else:
        raise ScenarioError("unknown family/scenario %r" % (family,))
    pub = build_public(seed)
    hidden, init = _base_hidden(seed, fam_id, pub, test=(base == "test"))
    sc = dict(version=S.ENV_VERSION, seed=seed, family=family, public=pub,
              hidden=hidden, init=init)
    if adv:
        ADVERSARIAL[adv]["apply"](sc)
    validate_scenario(sc)
    return sc


# ------------------------------------------------------- adversarial library
def _peak_t(day):
    return day * DAY + 18


def _gens_of(sc, ty):
    return [g["id"] for g in sc["public"]["gens"] if g["type"] == ty]


def _largest(sc, ty):
    gs = [g for g in sc["public"]["gens"] if g["type"] == ty]
    return max(gs, key=lambda g: (g["cap"], -g["id"]))["id"]


def _ties(sc):
    return [l["id"] for l in sc["public"]["lines"] if l["kind"] == "tie"]


def _h(sc):
    return sc["hidden"]


ADVERSARIAL = {}


def scenario(name, category, description):
    def deco(fn):
        ADVERSARIAL[name] = dict(name=name, category=category,
                                 description=description, apply=fn)
        return fn
    return deco


@scenario("heat_wave_area", "weather", "Area 0 demand +25% and 3x line hazard for days 2-4.")
def _(sc):
    _h(sc)["heat"] = [dict(area=0, start=2 * DAY, end=5 * DAY, demand_pm=1250, hazard_pm=3000)]


@scenario("heat_wave_system", "weather", "System-wide demand +16% for two days at mid-week.")
def _(sc):
    _h(sc)["heat"] = [dict(area=-1, start=3 * DAY, end=5 * DAY, demand_pm=1160, hazard_pm=2000)]


@scenario("polar_vortex_gas", "fuel", "Demand +15% while pipeline gas is capped at 55% for 48h.")
def _(sc):
    _h(sc)["heat"] = [dict(area=-1, start=2 * DAY, end=4 * DAY, demand_pm=1150, hazard_pm=1500)]
    _h(sc)["gas_cap"] = [dict(start=2 * DAY, end=4 * DAY, cap_pm=550)]


@scenario("wind_drought", "renewables", "Actual wind 25% of forecast for three days (forecast unaware).")
def _(sc):
    _h(sc)["wind_events"] = [dict(start=2 * DAY, end=5 * DAY, factor_pm=250)]


@scenario("wind_ramp_down", "renewables", "Sudden 80% wind loss at the day-3 evening peak.")
def _(sc):
    _h(sc)["wind_events"] = [dict(start=_peak_t(3) - 3, end=_peak_t(3) + 6, factor_pm=200)]


@scenario("tie_line_attack", "adversary", "Adversary repeatedly trips the most loaded tie line.")
def _(sc):
    _h(sc)["line_attacks"] = [dict(tmin=t, tforce=t + 12, scope=-2, theta_pm=800)
                              for t in (30, 70, 110)]


@scenario("n2_contingency", "adversary", "Two most loaded lines trip simultaneously at the day-2 peak.")
def _(sc):
    _h(sc)["line_attacks"] = [dict(tmin=_peak_t(2), tforce=_peak_t(2), scope=-1, theta_pm=0),
                              dict(tmin=_peak_t(2), tforce=_peak_t(2), scope=-1, theta_pm=0)]


@scenario("largest_unit_trip", "contingency", "Largest coal unit trips at the day-2 and day-5 peaks.")
def _(sc):
    g = _largest(sc, S.COAL)
    _h(sc)["forced_trips"] = [dict(t=_peak_t(2), kind="gen", id=g, duration=20),
                              dict(t=_peak_t(5), kind="gen", id=g, duration=20)]


@scenario("cascade_seed", "adversary", "Low-threshold attacks on the most loaded line to seed cascades.")
def _(sc):
    _h(sc)["line_attacks"] = [dict(tmin=t, tforce=t + 20, scope=-1, theta_pm=700)
                              for t in (40, 90, 130)]


@scenario("sensor_blackout", "telemetry", "40% of flow meters freeze (stale values) from day 2.")
def _(sc):
    lines = list(range(0, S.N_LINE, 5)) + list(range(2, S.N_LINE, 7))
    _h(sc)["sensor_stale"] = [dict(line=l, start=2 * DAY) for l in sorted(set(lines))[:19]]


@scenario("spoofed_tie_meter", "telemetry", "A tie-line meter under-reads flow by 35% from day 1.")
def _(sc):
    _h(sc)["sensor_spoof"] = [dict(line=_ties(sc)[0], start=DAY, bias_pm=-350)]
    _h(sc)["line_attacks"] = [dict(tmin=3 * DAY, tforce=4 * DAY, scope=-2, theta_pm=850)]


@scenario("stale_scada", "telemetry", "Six meters freeze at random times; no flag is raised.")
def _(sc):
    _h(sc)["sensor_stale"] = [dict(line=(7 * k + 3) % S.N_LINE, start=20 + 15 * k) for k in range(6)]


@scenario("fuel_embargo_coal", "fuel", "Coal deliveries delayed by 96h; low starting stockpiles.")
def _(sc):
    _h(sc)["fuel_disruptions"] = [dict(start=0, end=S.T, extra_delay=96)]
    for g in _gens_of(sc, S.COAL):
        sc["init"]["fuel"][g] = sc["public"]["gens"][g]["fuel_cap"] * 220 // 1000


@scenario("oil_shortage", "fuel", "Peaker oil tanks low and oil deliveries disrupted.")
def _(sc):
    for g in _gens_of(sc, S.PEAKER):
        sc["init"]["fuel"][g] = sc["public"]["gens"][g]["fuel_cap"] * 150 // 1000
    _h(sc)["fuel_disruptions"] = [dict(start=0, end=4 * DAY, extra_delay=48)]


@scenario("gas_curtailment", "fuel", "Pipeline gas capped at 45% on days 4-6.")
def _(sc):
    _h(sc)["gas_cap"] = [dict(start=4 * DAY, end=7 * DAY, cap_pm=450)]


@scenario("crew_strike", "operations", "Only one repair crew is available on days 2-5.")
def _(sc):
    _h(sc)["crew_limit"] = [dict(start=2 * DAY, end=6 * DAY, crews=1)]
    _h(sc)["line_attacks"] = [dict(tmin=2 * DAY + 6, tforce=3 * DAY, scope=-1, theta_pm=850)]


@scenario("aging_fleet", "equipment", "Generator condition 200-500 with elevated forced-outage hazard.")
def _(sc):
    _h(sc)["gen_cond0"] = [200 + (37 * g) % 300 for g in range(S.N_GEN)]
    _h(sc)["gen_hazard_k"] = 120


@scenario("fragile_lines", "equipment", "Line health 400-650 and 4x base failure hazard.")
def _(sc):
    _h(sc)["line_health0"] = [400 + (53 * l) % 250 for l in range(S.N_LINE)]
    _h(sc)["line_hazard_ppm"] *= 4


@scenario("forecast_bias_low", "forecast", "Demand forecasts are 9% too low all week.")
def _(sc):
    _h(sc)["forecast_bias_pm"] = -90


@scenario("forecast_bias_high", "forecast", "Demand forecasts are 9% too high (over-commitment bait).")
def _(sc):
    _h(sc)["forecast_bias_pm"] = 90


@scenario("battery_failure", "equipment", "All batteries fail at hour 30.")
def _(sc):
    _h(sc)["battery_fail"] = [dict(bat=b, start=30) for b in range(S.N_BAT)]


@scenario("island_split", "adversary", "Both ties into area 2 are cut at the day-3 peak.")
def _(sc):
    ties = [l for l in sc["public"]["lines"] if l["kind"] == "tie"
            and (l["fr"] // 8 == 2 or l["to"] // 8 == 2)]
    _h(sc)["forced_trips"] = [dict(t=_peak_t(3), kind="line", id=l["id"]) for l in ties]


@scenario("min_gen_trap", "economics", "Low demand + high wind overnight: inflexible coal must be managed.")
def _(sc):
    _h(sc)["peak_pm"] = 880
    _h(sc)["wind_base_pm"] = [650, 650, 650]


@scenario("evening_double_peak", "weather", "Heat raises evening peaks while wind dies at dusk (days 1-3).")
def _(sc):
    _h(sc)["heat"] = [dict(area=-1, start=DAY, end=4 * DAY, demand_pm=1100, hazard_pm=1500)]
    _h(sc)["wind_events"] = [dict(start=DAY + 16, end=4 * DAY, factor_pm=350)]


@scenario("hydro_drought", "renewables", "Hydro energy budgets cut to 35%.")
def _(sc):
    _h(sc)["hydro_budget"] = [x * 350 // 1000 for x in _h(sc)["hydro_budget"]]


@scenario("emissions_squeeze", "economics", "Weekly emissions cap cut to 55% (public), raising coal's true cost.")
def _(sc):
    sc["public"]["emis_cap_t"] = sc["public"]["emis_cap_t"] * 550 // 1000


@scenario("multi_attack_storm", "adversary", "Five state-adaptive line attacks plus a generator attack.")
def _(sc):
    _h(sc)["line_attacks"] = [dict(tmin=t, tforce=t + 10, scope=-1, theta_pm=820)
                              for t in (20, 50, 80, 110, 140)]
    _h(sc)["gen_attacks"] = [dict(t=96, duration=24)]


@scenario("black_start", "contingency", "Episode starts with two coal units forced out and a tie damaged.")
def _(sc):
    coal = _gens_of(sc, S.COAL)[:2]
    _h(sc)["forced_trips"] = [dict(t=0, kind="gen", id=g, duration=18) for g in coal] + \
        [dict(t=0, kind="line", id=_ties(sc)[1])]


@scenario("congested_import", "network", "Area 3 load +30% with its strongest tie derated (import-limited).")
def _(sc):
    _h(sc)["heat"] = [dict(area=3, start=0, end=S.T, demand_pm=1300, hazard_pm=1000)]
    ties = [l for l in sc["public"]["lines"] if l["kind"] == "tie" and
            (l["fr"] // 8 == 3 or l["to"] // 8 == 3)]
    _h(sc)["forced_trips"] = [dict(t=DAY, kind="line", id=max(ties, key=lambda l: l["cap"])["id"])]


@scenario("rolling_outages", "contingency", "The largest online unit is attacked at every daily peak.")
def _(sc):
    _h(sc)["gen_attacks"] = [dict(t=_peak_t(d), duration=10) for d in range(1, 7)]


@scenario("late_week_crisis", "weather", "Heat wave + attacks on days 6-7 (end-of-horizon fuel planning).")
def _(sc):
    _h(sc)["heat"] = [dict(area=-1, start=5 * DAY, end=S.T, demand_pm=1150, hazard_pm=2500)]
    _h(sc)["line_attacks"] = [dict(tmin=5 * DAY + 10, tforce=6 * DAY, scope=-1, theta_pm=800)]
    _h(sc)["gas_cap"] = [dict(start=5 * DAY, end=S.T, cap_pm=700)]


@scenario("quiet_week_bait", "economics", "No attacks, mild weather: punishes over-conservative operation.")
def _(sc):
    h = _h(sc)
    h.update(line_attacks=[], gen_attacks=[], heat=[], wind_events=[], gas_cap=[],
             fuel_disruptions=[], sensor_stale=[], sensor_spoof=[], peak_pm=960)


@scenario("sensor_and_attack", "telemetry", "The adversary's target tie meter is spoofed before the attack.")
def _(sc):
    t0 = _ties(sc)[2]
    _h(sc)["sensor_spoof"] = [dict(line=t0, start=12, bias_pm=-300)]
    _h(sc)["line_attacks"] = [dict(tmin=48, tforce=72, scope=-2, theta_pm=780),
                              dict(tmin=100, tforce=120, scope=-2, theta_pm=780)]


ADV_NAMES = tuple(ADVERSARIAL)


def adversarial_catalog():
    """Public catalog: names, categories, descriptions (no parameters)."""
    return [dict(name=v["name"], category=v["category"], description=v["description"])
            for v in ADVERSARIAL.values()]


# -------------------------------------------------------------- validation
def validate_scenario(sc):
    def need(c, m):
        if not c:
            raise ScenarioError(m)
    need(type(sc) is dict and sc.get("version") == S.ENV_VERSION, "version")
    pub, hid, init = sc["public"], sc["hidden"], sc["init"]
    need(len(pub["buses"]) == S.N_BUS and len(pub["lines"]) == S.N_LINE, "sizes")
    need(len(pub["gens"]) == S.N_GEN and len(pub["bats"]) == S.N_BAT, "sizes")
    for l in pub["lines"]:
        need(l["b"] > 0 and l["cap"] > 0 and l["fr"] != l["to"], "line")
    for g in pub["gens"]:
        need(0 <= g["pmin"] <= g["cap"] and g["ramp"] > 0, "gen")
    need(len(init["fuel"]) == S.N_GEN and len(init["online"]) == S.N_GEN, "init")
    for g in pub["gens"]:
        need(0 <= init["fuel"][g["id"]] <= max(g["fuel_cap"], 0), "init fuel")
    need(len(hid["gen_cond0"]) == S.N_GEN and len(hid["line_health0"]) == S.N_LINE, "hidden")
    need(sum(b["load_w"] for b in pub["buses"]) > 0, "loads")
    need(pub["peak_nominal"] * max(hid["peak_pm"], 1) // 1000 * 1300 // 1000
         <= S.MAX_TOTAL_DEMAND, "demand bound")
    for e in hid["heat"]:
        need(e["demand_pm"] <= 1300, "heat bound")
    return True


def public_static(sc):
    """Everything an agent may know before the first step."""
    pub = copy.deepcopy(sc["public"])
    return dict(env_id=S.ENV_ID, version=S.ENV_VERSION, horizon=S.T,
                n_bus=S.N_BUS, n_line=S.N_LINE, n_gen=S.N_GEN, n_bat=S.N_BAT,
                daily_profile=list(S.DAILY_PROFILE), weekday_pm=list(S.WEEKDAY_PM),
                **pub)


def scenario_commitment(sc):
    return sha256_hex(canonical_json(sc))


def hidden_seeds(family, n, key):
    if not isinstance(key, (bytes, bytearray)) or len(key) < 16:
        raise ScenarioError("hidden-seed key must be >= 16 bytes")
    return [int.from_bytes(hmac.new(bytes(key), ("%s:%d" % (family, i)).encode(),
                                    hashlib.sha256).digest()[:8], "big") for i in range(n)]


def all_families():
    return list(FAMILIES) + ["adv:" + n for n in ADV_NAMES]
