"""Verifier strictness: never trust client-reported results; detect tampering."""

import json

import pytest

from helpers import play
from aegis.core import spec as S
from aegis.core.verifier import strict, verify


def _sub(seed=3, family="train"):
    env, _ = play(seed, family, rng_seed=4, max_steps=200)
    sub = dict(env_version=S.ENV_VERSION, seed=seed, family=family,
               actions=env.action_log(), commitment=env.commitment())
    return env, sub


def test_honest_accepted():
    env, sub = _sub()
    rep = verify(sub, env_trace=env.trace())
    assert rep["verdict"] == "accepted" and strict(rep) and rep["score"] == env._st["score"]


def test_forged_claims_flagged_and_ignored():
    env, sub = _sub()
    sub["claims"] = {"score": 0, "cost": 1, "rewards": [0] * len(sub["actions"])}
    rep = verify(sub)
    assert rep["score"] == env._st["score"]
    assert {i["detail"]["field"] for i in rep["issues"] if i["code"] == "claim_mismatch"} == {"score", "cost", "rewards"}
    assert not strict(rep)


def test_tampered_trace_located():
    env, sub = _sub()
    tr = env.trace()
    tr[5]["chain"] = "0" * 64
    rep = verify(sub, env_trace=tr)
    assert rep["verdict"] == "rejected"
    assert [i for i in rep["issues"] if i["code"] == "trace_mismatch"][0]["detail"]["step"] == 5


def test_tampered_action_detected():
    env, sub = _sub()
    a = json.loads(sub["actions"][3])
    a["dispatch"][0] = max(0, a["dispatch"][0] - 1)
    sub["actions"][3] = json.dumps(a, sort_keys=True, separators=(",", ":"))
    assert verify(sub, env_trace=env.trace())["verdict"] == "rejected"


@pytest.mark.parametrize("mut,code", [
    (lambda s: s.update(env_version="x"), "version_mismatch"),
    (lambda s: s.update(seed=-1), "bad_seed_or_family"),
    (lambda s: s.update(family="nope"), "bad_seed_or_family"),
    (lambda s: s.update(commitment="0" * 64), "commitment_mismatch"),
    (lambda s: s["actions"].__setitem__(0, s["actions"][0].replace(",", ", ")), "action_not_canonical"),
    (lambda s: s["actions"].__setitem__(0, {"dispatch": []}), "action_not_text"),
    (lambda s: s.update(actions=s["actions"][:2]), "incomplete_episode"),
    (lambda s: s.update(actions=s["actions"] + s["actions"][-1:] * 2), "actions_after_termination"),
])
def test_malformed_submissions(mut, code):
    env, sub = _sub()
    mut(sub)
    rep = verify(sub)
    assert rep["verdict"] == "rejected" and code in [i["code"] for i in rep["issues"]]
