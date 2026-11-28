"""Differential testing: env.py vs the independent oracle, every family."""

import pytest

from helpers import play
from aegis.core import oracle
from aegis.core.scenario import all_families


def agree(env, family, seed):
    res = oracle.replay(env.action_log(), seed=seed, family=family)
    tr = env.trace()
    assert [x["chain"] for x in tr] == res["chains"], "state-hash divergence"
    assert [x["reward"] for x in tr] == res["rewards"]
    assert [x["components"] for x in tr] == res["components"]
    assert res["score"] == env._st["score"] and res["cost"] == env._st["cost"]
    assert res["invariant_failures"] == []
    assert res["complete"] and res["actions_after_end"] == 0
    return res


@pytest.mark.parametrize("family", all_families())
def test_random_play_agrees(family):
    env, _ = play(5, family, rng_seed=7)
    agree(env, family, 5)


@pytest.mark.parametrize("family", ["train", "test", "adv:cascade_seed", "adv:island_split"])
def test_malformed_play_agrees(family):
    env, infos = play(9, family, rng_seed=1, bad=0.3)
    assert any(not i["valid"] for i in infos)
    agree(env, family, 9)


@pytest.mark.parametrize("seed,family", [(0, "train"), (2, "train"), (4, "test"), (1, "adv:multi_attack_storm")])
def test_full_horizon_heuristic_agrees(seed, family):
    from aegis.agents.registry import make_agent
    from aegis.core.env import GridEnv
    env = GridEnv()
    obs, info = env.reset(seed=seed, options={"family": family})
    ag = make_agent("heuristic")
    ag.reset(obs, info["static"])
    done = False
    while not done:
        obs, _, te, tr, _ = env.step(ag.act(obs))
        done = te or tr
    res = agree(env, family, seed)
    assert len(res["chains"]) >= 100
