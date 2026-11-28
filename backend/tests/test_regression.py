"""Regression tests for bugs discovered during development, plus frozen
seed-based golden fixtures (any behavioural drift fails loudly)."""

import json
import os

import pytest

from helpers import ROOT, play
from aegis.agents.registry import make_agent
from aegis.core import oracle
from aegis.core import spec as S
from aegis.core.env import GridEnv

GOLDEN = os.path.join(ROOT, "tests", "golden.json")


def test_bug1_output_list_aliasing_in_power_balance_ledger():
    """BUG (found by the oracle's independent power-balance invariant): the
    per-step output list was stored into state and then mutated by start-up
    completion (g_p[g] = pmin), so the ledger read a modified value. Fixed by
    copying. Reproduce: any step where a unit finishes start-up must balance."""
    env, infos = play(0, "train", rng_seed=3, bad=0.05)
    w = oracle.World(env._sc)
    s = oracle.initial_state(w)
    startups = 0
    for text in env.action_log():
        s2, info = oracle.transition(w, s, text)
        if any(a == S.STARTING and b == S.ONLINE for a, b in zip(s["g_status"], s2["g_status"])):
            startups += 1
            assert oracle.water_ok(info)
        s = s2
    assert startups > 0, "fixture must exercise a start-up completion"


def test_bug2_heuristic_reorder_point_covers_lead_time():
    """BUG (found in baseline calibration): the heuristic's fuel re-order point
    (36h of burn) was shorter than the 48h coal lead time, so coal units
    stocked out on seed 0 at t=55 although capacity to re-order existed.
    Property after the fix: whenever stock + pending falls below lead-time
    coverage at full output and there is tank room, an order is placed.
    (Some seeds START with < 48h of stock; such early stockouts are inherent.)"""
    env = GridEnv()
    obs, info = env.reset(seed=0)
    ag = make_agent("heuristic")
    ag.reset(obs, info["static"])
    gens = info["static"]["gens"]
    coal = [g["id"] for g in gens if g["type"] == S.COAL]
    checked = 0
    done = False
    while not done:
        a = ag.act(obs)
        for g in coal:
            have = obs["gen_fuel"][g] + obs["pending_fuel"][g]
            room = gens[g]["fuel_cap"] - have
            if have < gens[g]["cap"] * S.FUEL_LEAD[S.COAL] and room > 0:
                assert a["fuel"][g] > 0, "no re-order at t=%d" % obs["t"]
                checked += 1
        obs, _, te, tr, _ = env.step(a)
        done = te or tr
    assert checked > 0


def test_bug3_ws_backlog_dedupe_by_time_index():
    """BUG (found in review): WebSocket resume logic mixed frame indices and
    frame times. Frames now carry `t` and the server drops live frames with
    t <= last sent; frame t values are strictly increasing."""
    from aegis.services.episodes import run_headless
    out = run_headless("greedy", 1, "train")
    ts = [f["t"] for f in out["frames"]]
    assert ts == sorted(set(ts)) and ts[0] == 0


def _golden_now():
    cases = {}
    for seed, fam in [(0, "train"), (1, "test"), (7, "adv:cascade_seed"), (2 ** 64 - 1, "train")]:
        env, _ = play(seed, fam, rng_seed=5, bad=0.05, max_steps=60)
        cases["%s:%d" % (fam, seed)] = [env.commitment(), env.final_chain(), env._st["score"]]
    return {"version": S.ENV_VERSION, "cases": cases}


def test_golden_fixtures():
    now = _golden_now()
    if not os.path.exists(GOLDEN) or os.environ.get("AEGIS_REGEN_GOLDEN"):
        with open(GOLDEN, "w") as fh:
            json.dump(now, fh, indent=1, sort_keys=True)
        pytest.skip("golden fixtures (re)generated")
    with open(GOLDEN) as fh:
        gold = json.load(fh)
    assert gold == now, "behavioural drift: bump ENV_VERSION and regenerate deliberately"
