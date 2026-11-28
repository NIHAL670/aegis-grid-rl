"""The adversarial scenario library (33 scenarios).

For EVERY scenario: (1) it builds and validates, (2) its specific mechanism
demonstrably manifests (targeted check below), and (3) env and oracle agree
bit-for-bit under heuristic control for 60 steps.
"""

import copy

import pytest

from aegis.agents.registry import make_agent
from aegis.core import oracle
from aegis.core import spec as S
from aegis.core.env import (GridEnv, battery_failed, bus_demand, crews_total, gas_cap_total,
                            wind_available)
from aegis.core.scenario import ADV_NAMES, ADVERSARIAL, sample_scenario

SEED = 11
DAY = 24


def scen(name):
    return sample_scenario(SEED, "adv:" + name)


def unmodified(name):
    """The same family's hidden parameters BEFORE the scenario override."""
    from aegis.core.scenario import _base_hidden, build_public
    pub = build_public(SEED)
    hidden, init = _base_hidden(SEED, 100 + ADV_NAMES.index(name), pub)
    return hidden, init


def run(name, steps=S.T, agent="heuristic"):
    env = GridEnv()
    obs, info = env.reset(seed=SEED, options={"family": "adv:" + name})
    ag = make_agent(agent)
    ag.reset(obs, info["static"])
    hist = []
    done = False
    while not done and len(hist) < steps:
        obs, r, te, tr, inf = env.step(ag.act(obs))
        inf["obs"] = obs
        inf["state"] = copy.deepcopy(env._st)
        hist.append(inf)
        done = te or tr
    return env, hist


def demand_ratio(sc, area, t):
    base = copy.deepcopy(sc)
    base["hidden"]["heat"] = []
    bs = [b["id"] for b in sc["public"]["buses"] if area in (-1, b["area"])]
    return sum(bus_demand(sc, b, t) for b in bs) / max(1, sum(bus_demand(base, b, t) for b in bs))


def wind_ratio(sc, t):
    base = copy.deepcopy(sc)
    base["hidden"]["wind_events"] = []
    ws = [g for g in sc["public"]["gens"] if g["type"] == S.WIND]
    a = sum(wind_available(sc, k, g["cap"], t) for k, g in enumerate(ws))
    b = sum(wind_available(base, k, g["cap"], t) for k, g in enumerate(ws))
    return a / max(1, b)


def gas_full(sc):
    return sum(g["cap"] for g in sc["public"]["gens"] if g["type"] == S.GAS)


def attacks_fired(hist):
    return any(hist[-1]["state"]["attacks_used"])


CHECKS = {}


def check(name):
    def deco(fn):
        CHECKS[name] = fn
        return fn
    return deco


@check("heat_wave_area")
def _(sc):
    assert demand_ratio(sc, 0, 3 * DAY + 12) > 1.2
    assert demand_ratio(sc, 1, 3 * DAY + 12) == 1.0


@check("heat_wave_system")
def _(sc):
    assert demand_ratio(sc, -1, 4 * DAY) > 1.1


@check("polar_vortex_gas")
def _(sc):
    assert gas_cap_total(sc, 3 * DAY) < gas_full(sc) * 0.6 and demand_ratio(sc, -1, 3 * DAY) > 1.1


@check("wind_drought")
def _(sc):
    assert wind_ratio(sc, 3 * DAY + 5) <= 0.26


@check("wind_ramp_down")
def _(sc):
    assert wind_ratio(sc, 3 * DAY + 18) <= 0.21


@check("tie_line_attack")
def _(sc):
    env, hist = run("tie_line_attack", 130)
    ties = {l["id"] for l in sc["public"]["lines"] if l["kind"] == "tie"}
    hit = {l for h in hist for l in h["tripped"]}
    assert attacks_fired(hist) and hit & ties


@check("n2_contingency")
def _(sc):
    env, hist = run("n2_contingency", 2 * DAY + 19)
    assert len(hist[2 * DAY + 18]["tripped"]) >= 2


@check("largest_unit_trip")
def _(sc):
    env, hist = run("largest_unit_trip", 2 * DAY + 19)
    g = sc["hidden"]["forced_trips"][0]["id"]
    assert hist[2 * DAY + 18]["state"]["g_status"][g] == S.FORCED


@check("cascade_seed")
def _(sc):
    env, hist = run("cascade_seed", 160)
    assert attacks_fired(hist)


@check("sensor_blackout")
def _(sc):
    env, hist = run("sensor_blackout", 3 * DAY)
    stale = [e["line"] for e in sc["hidden"]["sensor_stale"]]
    frozen = 0
    for l in stale:
        vals = [h["obs"]["line_flow"][l] for h in hist[2 * DAY + 1:3 * DAY]
                if h["obs"]["line_status"][l] == S.LINE_IN and sc["public"]["metered"][l]]
        if len(vals) > 5 and len(set(vals)) == 1:
            frozen += 1
    assert frozen >= 5


@check("spoofed_tie_meter")
def _(sc):
    env, hist = run("spoofed_tie_meter", 40)
    l = sc["hidden"]["sensor_spoof"][0]["line"]
    ratios = [h["obs"]["line_flow"][l] / h["state"]["l_flow"][l] for h in hist[DAY + 1:]
              if abs(h["state"]["l_flow"][l]) > 40 and h["obs"]["line_flow_valid"][l]]
    assert ratios and max(ratios) < 0.8


@check("stale_scada")
def _(sc):
    assert len(sc["hidden"]["sensor_stale"]) == 6


@check("fuel_embargo_coal")
def _(sc):
    from aegis.core.env import delivery_delay
    assert delivery_delay(sc, 10) == 96
    coal = [g for g in sc["public"]["gens"] if g["type"] == S.COAL]
    assert all(sc["init"]["fuel"][g["id"]] <= g["fuel_cap"] * 0.23 for g in coal)


@check("oil_shortage")
def _(sc):
    pk = [g for g in sc["public"]["gens"] if g["type"] == S.PEAKER]
    assert all(sc["init"]["fuel"][g["id"]] <= g["fuel_cap"] * 0.16 for g in pk)


@check("gas_curtailment")
def _(sc):
    assert gas_cap_total(sc, 5 * DAY) <= gas_full(sc) * 0.45 and gas_cap_total(sc, DAY) == gas_full(sc)


@check("crew_strike")
def _(sc):
    assert crews_total(sc, 3 * DAY) == 1 and crews_total(sc, DAY) == S.N_CREW


@check("aging_fleet")
def _(sc):
    assert max(sc["hidden"]["gen_cond0"]) < 500


@check("fragile_lines")
def _(sc):
    hidden, _ = unmodified("fragile_lines")
    assert max(sc["hidden"]["line_health0"]) < 650
    assert sc["hidden"]["line_hazard_ppm"] == 4 * hidden["line_hazard_ppm"]


@check("forecast_bias_low")
def _(sc):
    env, hist = run("forecast_bias_low", 30)
    f = sum(sum(env._observe()["area_forecast"][a][0] for a in range(4)) for _ in [0])
    assert sc["hidden"]["forecast_bias_pm"] == -90
    assert f < sum(env.demand(env._st["t"])) * 0.97


@check("forecast_bias_high")
def _(sc):
    env, hist = run("forecast_bias_high", 30)
    f = sum(env._observe()["area_forecast"][a][0] for a in range(4))
    assert f > sum(env.demand(env._st["t"])) * 1.03


@check("battery_failure")
def _(sc):
    env, hist = run("battery_failure", 35)
    assert all(battery_failed(sc, i, 31) for i in range(S.N_BAT))
    assert hist[-1]["obs"]["bat_lo"] == [0, 0, 0] and hist[-1]["obs"]["bat_hi"] == [0, 0, 0]


@check("island_split")
def _(sc):
    env, hist = run("island_split", 3 * DAY + 19)
    assert hist[3 * DAY + 18]["islands"] >= 2


@check("min_gen_trap")
def _(sc):
    assert sc["hidden"]["peak_pm"] == 880 and min(sc["hidden"]["wind_base_pm"]) >= 650


@check("evening_double_peak")
def _(sc):
    assert demand_ratio(sc, -1, DAY + 18) > 1.05 and wind_ratio(sc, DAY + 18) <= 0.36


@check("hydro_drought")
def _(sc):
    hidden, _ = unmodified("hydro_drought")
    assert sum(sc["hidden"]["hydro_budget"]) <= 0.36 * sum(hidden["hydro_budget"]) + 2


@check("emissions_squeeze")
def _(sc):
    base = sample_scenario(SEED, "train")
    assert sc["public"]["emis_cap_t"] == base["public"]["emis_cap_t"] * 550 // 1000


@check("multi_attack_storm")
def _(sc):
    env, hist = run("multi_attack_storm", 100)
    assert sum(hist[-1]["state"]["attacks_used"]) >= 2


@check("black_start")
def _(sc):
    env, hist = run("black_start", 2)
    coal = [g["id"] for g in sc["public"]["gens"] if g["type"] == S.COAL][:2]
    assert all(hist[0]["state"]["g_status"][g] == S.FORCED for g in coal)


@check("congested_import")
def _(sc):
    assert demand_ratio(sc, 3, 50) > 1.25


@check("rolling_outages")
def _(sc):
    env, hist = run("rolling_outages", DAY + 19)
    assert S.FORCED in hist[DAY + 18]["state"]["g_status"]


@check("late_week_crisis")
def _(sc):
    assert demand_ratio(sc, -1, 6 * DAY) > 1.1 and gas_cap_total(sc, 6 * DAY) < gas_full(sc)


@check("quiet_week_bait")
def _(sc):
    h = sc["hidden"]
    assert not (h["line_attacks"] or h["gen_attacks"] or h["heat"] or h["wind_events"])


@check("sensor_and_attack")
def _(sc):
    assert sc["hidden"]["sensor_spoof"][0]["line"] in {l["id"] for l in sc["public"]["lines"] if l["kind"] == "tie"}
    env, hist = run("sensor_and_attack", 75)
    assert attacks_fired(hist)


def test_library_size_and_catalog():
    assert len(ADV_NAMES) >= 30
    assert set(CHECKS) == set(ADV_NAMES), "every scenario needs a mechanism check"
    for v in ADVERSARIAL.values():
        assert v["description"] and v["category"]


@pytest.mark.parametrize("name", ADV_NAMES)
def test_scenario_mechanism(name):
    CHECKS[name](scen(name))


@pytest.mark.parametrize("name", ADV_NAMES)
def test_scenario_env_oracle_agree(name):
    env, hist = run(name, 60)
    res = oracle.replay(env.action_log(), seed=SEED, family="adv:" + name)
    assert [x["chain"] for x in env.trace()] == res["chains"]
    assert res["invariant_failures"] == []
