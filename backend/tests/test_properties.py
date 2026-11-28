"""Episode-level property-based tests (Hypothesis)."""

import json

from hypothesis import given
from hypothesis import strategies as st

from helpers import play
from aegis.core import oracle
from aegis.core import spec as S
from aegis.core.env import GridEnv
from aegis.core.scenario import all_families

seeds = st.integers(0, 2 ** 64 - 1)
fams = st.sampled_from(all_families())


@given(seeds, fams, st.integers(0, 10 ** 6), st.sampled_from([0.0, 0.1, 0.4]))
def test_invariants_and_agreement_hold_for_any_play(seed, family, rng, bad):
    env, infos = play(seed, family, rng_seed=rng, bad=bad, max_steps=40)
    res = oracle.replay(env.action_log(), seed=seed, family=family)
    assert res["invariant_failures"] == []
    assert [x["chain"] for x in env.trace()] == res["chains"]


@given(seeds, st.integers(0, 10 ** 6))
def test_reward_decomposes_exactly(seed, rng):
    env, infos = play(seed, "train", rng_seed=rng, max_steps=30)
    for inf in infos:
        c = inf["components"]
        cost = sum(v for k, v in c.items() if k not in ("term_penalty", "terminal_value"))
        assert inf["reward"] == -cost - c["term_penalty"] + c["terminal_value"]
    assert sum(i["reward"] for i in infos) == env._st["score"]


@given(seeds, st.integers(0, 10 ** 6))
def test_physical_bounds(seed, rng):
    env, infos = play(seed, "test", rng_seed=rng, max_steps=30)
    gens = env._sc["public"]["gens"]
    for inf in infos:
        o = inf["obs"]
        for g, gen in enumerate(gens):
            assert 0 <= o["gen_output"][g] <= gen["cap"]
            assert o["gen_lo"][g] <= o["gen_hi"][g]
        for i, b in enumerate(env._sc["public"]["bats"]):
            assert 0 <= o["bat_soc"][i] <= b["emax"]
            assert o["bat_lo"][i] <= 0 <= o["bat_hi"][i]
        assert 0 <= inf["unserved"] and inf["islands"] >= 1


# fuzzing: arbitrary JSON values as actions never crash env or oracle
json_values = st.recursive(
    st.none() | st.booleans() | st.integers(-10 ** 20, 10 ** 20) | st.floats(allow_nan=False, allow_infinity=False) | st.text(max_size=8),
    lambda ch: st.lists(ch, max_size=6) | st.dictionaries(st.sampled_from(
        ["dispatch", "commit", "storage", "shed", "switch", "crew", "fuel", "x"]), ch, max_size=6),
    max_leaves=40)


@given(json_values)
def test_fuzzed_actions_never_crash_and_agree(a):
    env = GridEnv()
    env.reset(seed=1)
    env.step(a)
    env.step(a)
    res = oracle.replay(env.action_log(), seed=1, family="train")
    assert [x["chain"] for x in env.trace()] == res["chains"]


@given(st.lists(st.integers(0, 2), min_size=S.N_GEN, max_size=S.N_GEN))
def test_commit_vectors_validate_consistently(commit):
    env = GridEnv()
    obs, _ = env.reset(seed=2)
    a = {"dispatch": [0 if commit[g] == S.STOP else lo for g, lo in enumerate(obs["gen_lo"])],
         "commit": commit}
    _, _, _, _, info = env.step(a)
    w = oracle.World(env._sc)
    _, errs = oracle.check(w, oracle.initial_state(w), json.loads(env.action_log()[0]))
    assert errs == info["errors"]
