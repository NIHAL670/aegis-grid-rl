"""Server-side action validation and lifecycle edge cases."""

import copy

import numpy as np
import pytest

from aegis.core import oracle
from aegis.core import spec as S
from aegis.core.env import EnvError, GridEnv


def fresh(seed=3, family="train"):
    env = GridEnv()
    obs, info = env.reset(seed=seed, options={"family": family})
    return env, obs, info


def hold(obs):
    return {"dispatch": [min(max(p, lo), hi) for p, lo, hi in zip(obs["gen_output"], obs["gen_lo"], obs["gen_hi"])]}


def errs(env, a):
    _, r, _, _, info = env.step(a)
    return info["errors"], r, info


def agree(env):
    res = oracle.replay(env.action_log(), scenario=env._sc)
    assert [x["chain"] for x in env.trace()] == res["chains"]


@pytest.mark.parametrize("mut,code", [
    (lambda a: a["dispatch"].__setitem__(0, True), "E_TYPE_DISPATCH"),
    (lambda a: a["dispatch"].__setitem__(0, 1.0), "E_TYPE_DISPATCH"),
    (lambda a: a.__setitem__("dispatch", a["dispatch"][:-1]), "E_SHAPE_DISPATCH"),
    (lambda a: a.pop("dispatch"), "E_MISSING_DISPATCH"),
    (lambda a: a.__setitem__("reward", 10 ** 9), "E_UNKNOWN_KEY"),
    (lambda a: a.__setitem__("commit", [7] * S.N_GEN), "E_COMMIT_CODE"),
    (lambda a: a.__setitem__("storage", [10 ** 6] * S.N_BAT), "E_STORAGE_BOUNDS"),
    (lambda a: a.__setitem__("shed", [-1] * S.N_BUS), "E_SHED_BOUNDS"),
    (lambda a: a.__setitem__("switch", [9] * S.N_LINE), "E_SWITCH_CODE"),
    (lambda a: a.__setitem__("switch", [S.SW_CLOSE] * S.N_LINE), "E_SWITCH_CLOSE"),
    (lambda a: a.__setitem__("crew", [[1, 0]]), "E_REPAIR_NOT_DAMAGED"),
    (lambda a: a.__setitem__("crew", [[3, 0], [3, 0]]), "E_CREW_DUP"),
    (lambda a: a.__setitem__("crew", [[3, 0], [3, 1], [3, 2], [3, 3]]), "E_CREW_COUNT"),
    (lambda a: a.__setitem__("crew", [[9, 0]]), "E_CREW_TASK"),
    (lambda a: a.__setitem__("crew", [[3, 999]]), "E_CREW_TARGET"),
    (lambda a: a.__setitem__("crew", "inspect"), "E_SHAPE_CREW"),
    (lambda a: a.__setitem__("fuel", [S.FUEL_ORDER_MAX + 1] + [0] * (S.N_GEN - 1)), "E_FUEL_BOUNDS"),
])
def test_invalid_actions_rejected_with_code(mut, code):
    env, obs, _ = fresh()
    a = hold(obs)
    mut(a)
    e, r, info = errs(env, a)
    assert code in e and not info["valid"]
    assert info["components"]["invalid"] == S.INVALID_PENALTY
    agree(env)


@pytest.mark.parametrize("bad", [None, [], "dispatch", 7, float("nan")])
def test_non_dict_and_unencodable(bad):
    env, obs, _ = fresh()
    e, _, _ = errs(env, bad)
    assert e in (["E_NOT_DICT"], ["E_UNENCODABLE"])


def test_nan_inside_action_unencodable():
    env, obs, _ = fresh()
    a = hold(obs)
    a["dispatch"][2] = float("inf")
    assert errs(env, a)[0] == ["E_UNENCODABLE"]
    assert env.action_log()[-1] is None
    agree(env)


def test_oversize_action_rejected():
    env, obs, _ = fresh()
    a = hold(obs)
    a["crew"] = [[3, 0]] * 5000
    assert errs(env, a)[0] == ["E_UNENCODABLE"]


def test_ramp_boundaries_are_valid_and_one_past_invalid():
    env, obs, _ = fresh()
    a = {"dispatch": list(obs["gen_hi"])}
    assert errs(env, a)[0] == []
    obs = env._observe()
    g = next(g for g in range(S.N_GEN) if obs["gen_status"][g] == S.ONLINE and obs["gen_hi"][g] < 900
             and env._sc["public"]["gens"][g]["type"] != S.WIND and obs["gen_hi"][g] < env._sc["public"]["gens"][g]["cap"])
    b = {"dispatch": list(obs["gen_hi"])}
    b["dispatch"][g] += 1
    assert "E_DISPATCH_BOUNDS" in errs(env, b)[0]


def test_min_up_down_and_stop_requires_zero_dispatch():
    env, obs, _ = fresh()
    g = next(g for g in range(S.N_GEN) if obs["gen_can_stop"][g])
    a = hold(obs)
    a["commit"] = [0] * S.N_GEN
    a["commit"][g] = S.STOP
    a["dispatch"][g] = obs["gen_hi"][g] if obs["gen_hi"][g] > 0 else 1
    assert "E_DISPATCH_BOUNDS" in errs(env, a)[0]
    a["dispatch"][g] = 0
    obs = env._observe()
    a2 = hold(obs)
    a2["commit"] = [0] * S.N_GEN
    a2["commit"][g] = S.STOP
    a2["dispatch"][g] = 0
    assert errs(env, a2)[0] == []
    obs = env._observe()
    a3 = hold(obs)
    a3["commit"] = [0] * S.N_GEN
    a3["commit"][g] = S.START  # min_down not yet satisfied for multi-step units
    if env._sc["public"]["gens"][g]["min_down"] > 1:
        assert "E_COMMIT_START" in errs(env, a3)[0]
    agree(env)


def test_bool_commit_and_crew_codes_rejected():
    env, obs, _ = fresh()
    a = hold(obs)
    a["commit"] = [False] * S.N_GEN
    assert "E_TYPE_COMMIT" in errs(env, a)[0]
    a = hold(env._observe())
    a["crew"] = [[True, 0]]
    assert "E_CREW_TASK" in errs(env, a)[0]


def test_fuel_capacity_and_type():
    env, obs, info = fresh()
    gens = info["static"]["gens"]
    coal = next(g["id"] for g in gens if g["type"] == S.COAL)
    gas = next(g["id"] for g in gens if g["type"] == S.GAS)
    a = hold(obs)
    a["fuel"] = [0] * S.N_GEN
    a["fuel"][gas] = 10
    assert "E_FUEL_TYPE" in errs(env, a)[0]
    obs = env._observe()
    room = gens[coal]["fuel_cap"] - obs["gen_fuel"][coal] - obs["pending_fuel"][coal]
    a = hold(obs)
    a["fuel"] = [0] * S.N_GEN
    a["fuel"][coal] = min(room + 1, S.FUEL_ORDER_MAX + 0)
    if room + 1 <= S.FUEL_ORDER_MAX:
        assert "E_FUEL_CAPACITY" in errs(env, a)[0]


def test_shed_bounded_by_measured_load_not_hidden_truth():
    env, obs, _ = fresh()
    env.step(hold(obs))
    obs = env._observe()
    a = hold(obs)
    a["shed"] = [x + 1 for x in obs["bus_load"]]
    assert "E_SHED_BOUNDS" in errs(env, a)[0]
    a = hold(env._observe())
    a["shed"] = list(env._observe()["bus_load"])
    assert errs(env, a)[0] == []


def test_numpy_gymnasium_actions_accepted():
    env, obs, _ = fresh()
    a = {"dispatch": np.array(hold(obs)["dispatch"], dtype=np.int64),
         "commit": np.zeros(S.N_GEN, dtype=np.int64)}
    assert env.action_space["commit"].contains(a["commit"])
    assert errs(env, a)[0] == []
    agree(env)


def test_float_numpy_array_rejected():
    env, obs, _ = fresh()
    a = {"dispatch": np.array(hold(obs)["dispatch"], dtype=np.float64)}
    assert "E_TYPE_DISPATCH" in errs(env, a)[0]


def test_step_before_reset_and_after_end():
    env = GridEnv()
    with pytest.raises(EnvError):
        env.step({"dispatch": [0] * S.N_GEN})
    env, obs, _ = fresh()
    env._st["done"] = True
    with pytest.raises(EnvError):
        env.step(hold(obs))


def test_reset_determinism_and_isolation():
    a, _ = GridEnv().reset(seed=21, options={"family": "test"})
    e = GridEnv()
    e.reset(seed=5)
    for _ in range(5):
        e.step(hold(e._observe()))
    b, _ = e.reset(seed=21, options={"family": "test"})
    assert a == b


def test_observation_mutation_cannot_alter_env():
    def run(mutate):
        env, obs, _ = fresh(seed=8)
        for _ in range(30):
            a = hold(obs)
            if mutate:
                obs["gen_hi"][0] = 10 ** 6
                obs["line_status"][0] = 2
                obs["bat_soc"][0] = -5
            obs, _, te, tr, _ = env.step(a)
            if te or tr:
                break
        return env.final_chain()
    assert run(False) == run(True)


def test_observation_space_contains_observations():
    env, obs, _ = fresh()
    from aegis.core.env import to_numpy_obs
    for _ in range(5):
        assert env.observation_space.contains(to_numpy_obs(obs))
        obs, *_ = env.step(hold(obs))


def test_invalid_equals_hold_plus_penalty():
    e1, o1, _ = fresh(seed=4)
    e2, o2, _ = fresh(seed=4)
    _, r1, _, _, _ = e1.step(e1._hold())
    _, r2, _, _, _ = e2.step({"dispatch": "nope"})
    assert r1 - r2 == S.INVALID_PENALTY
    assert e1._st["g_p"] == e2._st["g_p"]


def test_collapse_terminates_with_dominating_penalty():
    env, obs, _ = fresh(seed=2)
    done = False
    info = None
    while not done:
        # dispatch nothing and stop everything: guaranteed blackout
        a = {"dispatch": list(obs["gen_lo"]), "shed": [0] * S.N_BUS}
        obs, r, te, tr, info = env.step(a)
        done = te or tr
        env._st["g_status"] = [S.OFF if s == S.ONLINE else s for s in env._st["g_status"]]
    assert info["reason"] == "collapse"
    assert info["components"]["term_penalty"] == S.termination_penalty(info["t"])
    assert S.termination_penalty(info["t"]) > (S.T - 1 - info["t"]) * S.MAX_STEP_LOSS
