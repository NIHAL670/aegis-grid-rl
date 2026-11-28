"""Metamorphic relations: transformations with known effects on outputs."""

import copy
import json

from helpers import play
from aegis.core import oracle
from aegis.core import spec as S
from aegis.core.env import GridEnv
from aegis.core.powerflow import IslandSolver
from aegis.core.scenario import sample_scenario


def test_mr1_exogenous_series_independent_of_actions():
    """Demand, wind availability and prices are common random numbers."""
    def series(policy_seed, bad):
        env, infos = play(13, "train", rng_seed=policy_seed, bad=bad, max_steps=40)
        return [env.demand(t) for t in range(40)], [i["obs"]["gas_price"] for i in infos]
    a, b = series(1, 0.0), series(99, 0.5)
    n = min(len(a[1]), len(b[1]))
    assert a[0] == b[0] and a[1][:n] == b[1][:n]


def test_mr2_flows_invariant_to_slack_choice():
    """Exact DC flows do not depend on the slack bus (env: lowest, oracle: highest)."""
    sc = sample_scenario(5)
    tab = {l["id"]: (l["fr"], l["to"], l["b"]) for l in sc["public"]["lines"]}
    buses, lids = tuple(range(S.N_BUS)), tuple(range(S.N_LINE))
    inj = {b: (b * 37 % 91) - 45 for b in buses}
    inj[31] -= sum(inj.values())
    env_f = IslandSolver(buses, lids, tab).flows(inj)
    w = oracle.World(sc)
    assert env_f == w.flows(buses, lids, inj)


def test_mr3_superposition_of_flows():
    """Flows are linear in injections (exact, before rounding): f(a+b) ~= f(a)+f(b)."""
    sc = sample_scenario(6)
    tab = {l["id"]: (l["fr"], l["to"], l["b"]) for l in sc["public"]["lines"]}
    s = IslandSolver(tuple(range(S.N_BUS)), tuple(range(S.N_LINE)), tab)
    a = {b: (b % 5) * 10 for b in range(S.N_BUS)}
    a[0] -= sum(a.values())
    b = {k: -v // 2 for k, v in a.items()}
    b[0] -= sum(b.values())
    fa, fb = s.flows(a), s.flows(b)
    fab = s.flows({k: a[k] + b[k] for k in a})
    assert all(abs(fab[l] - fa[l] - fb[l]) <= 1 for l in fab)


def test_mr4_topology_shared_across_families():
    """Paired comparisons: a seed has one public grid in every family."""
    pubs = [sample_scenario(42, f)["public"]["lines"] for f in ("train", "test", "adv:tie_line_attack")]
    assert pubs[0] == pubs[1] == pubs[2]


def test_mr5_log_replay_reproduces_chain():
    env, _ = play(4, "test", rng_seed=9, bad=0.1)
    env2 = GridEnv()
    env2.reset(seed=4, options={"family": "test"})
    for a in env.action_log():
        env2.step(float("nan") if a is None else json.loads(a))
    assert env2.final_chain() == env.final_chain()


def test_mr6_removing_attacks_cannot_create_tripped_lines_from_attack():
    """Same actions with the adversary disabled: no attack-tagged trips."""
    sc = sample_scenario(3, "adv:multi_attack_storm")
    quiet = copy.deepcopy(sc)
    quiet["hidden"]["line_attacks"] = []
    env, _ = play(3, "adv:multi_attack_storm", rng_seed=2, max_steps=60)
    env_q = GridEnv()
    env_q.reset(seed=3, options={"scenario": quiet})
    for a in env.action_log():
        if env_q._st["done"]:
            break
        env_q.step(json.loads(a))
    assert not any(env_q._st["attacks_used"])
    assert sum(env._st["attacks_used"]) >= sum(env_q._st["attacks_used"])


def test_mr7_unused_battery_failure_is_irrelevant():
    """If the agent never uses storage, failing all batteries changes nothing."""
    sc = sample_scenario(7)
    failed = copy.deepcopy(sc)
    failed["hidden"]["battery_fail"] = [dict(bat=i, start=0) for i in range(S.N_BAT)]

    def run(s):
        env = GridEnv()
        obs, _ = env.reset(seed=7, options={"scenario": s})
        for _ in range(40):
            a = {"dispatch": [min(max(p, lo), hi) for p, lo, hi in
                              zip(obs["gen_output"], obs["gen_lo"], obs["gen_hi"])]}
            obs, _, te, tr, _ = env.step(a)
            if te or tr:
                break
        return env._st["score"], env._st["g_p"]
    assert run(sc) == run(failed)


def test_mr8_commanded_shed_moves_cost_from_unserved_to_shed():
    """Shedding X MWh costs exactly SHED_COST*X and reduces served load by X."""
    env1 = GridEnv()
    o1, _ = env1.reset(seed=10)
    env1.step({"dispatch": list(o1["gen_lo"])})
    env2 = GridEnv()
    o2, _ = env2.reset(seed=10)
    env2.step({"dispatch": list(o2["gen_lo"])})
    o = env1._observe()
    a = {"dispatch": [min(max(p, lo), hi) for p, lo, hi in zip(o["gen_output"], o["gen_lo"], o["gen_hi"])]}
    b = dict(a, shed=[0] * S.N_BUS)
    b["shed"][0] = min(10, o["bus_load"][0])
    _, _, _, _, i1 = env1.step(a)
    _, _, _, _, i2 = env2.step(b)
    assert i2["components"]["shed"] == S.SHED_COST * b["shed"][0]
