"""Strict oracle-based episode verifier.

An episode submission is an action log plus identifying metadata. Rewards and
metrics are ALWAYS recomputed by the independent oracle; anything a client
claims is compared and flagged, never trusted.

submission = {
  "env_version": str, "seed": int, "family": str,
  "actions": [canonical-JSON-text | null, ...],
  "commitment": optional scenario commitment,
  "claims": optional {"score": int, "cost": int, "rewards": [int, ...]},
}
"""

from . import oracle
from . import spec as S
from .canon import decode_action, encode_action
from .scenario import ScenarioError, all_families, sample_scenario, validate_seed

ACCEPTED, REJECTED = "accepted", "rejected"


def verify(submission, env_trace=None, scenario=None):
    issues = []

    def flag(code, detail=None):
        issues.append({"code": code, "detail": detail})

    if type(submission) is not dict:
        return _report(REJECTED, [{"code": "malformed_submission", "detail": None}])
    if submission.get("env_version") != S.ENV_VERSION:
        flag("version_mismatch", submission.get("env_version"))
    seed, family = submission.get("seed"), submission.get("family", "train")
    if scenario is None:
        try:
            validate_seed(seed)
            if family not in all_families():
                raise ScenarioError("unknown family")
        except ScenarioError as e:
            flag("bad_seed_or_family", str(e))
            return _report(REJECTED, issues)
    acts = submission.get("actions")
    if type(acts) is not list:
        flag("actions_not_list")
        return _report(REJECTED, issues)
    for k, a in enumerate(acts):
        if a is not None and type(a) is not str:
            flag("action_not_text", k)
            return _report(REJECTED, issues)
        if type(a) is str:
            if len(a.encode("utf-8")) > S.MAX_ACTION_BYTES:
                flag("action_too_large", k)
                return _report(REJECTED, issues)
            if encode_action(decode_action(a), S.MAX_ACTION_BYTES) != a:
                flag("action_not_canonical", k)
                return _report(REJECTED, issues)
    if len(acts) > S.T:
        flag("too_many_actions", len(acts))
    sc = scenario if scenario is not None else sample_scenario(seed, family)
    res = oracle.replay(acts, scenario=sc)
    if "commitment" in submission and submission["commitment"] != res["commitment"]:
        flag("commitment_mismatch")
    if not res["complete"]:
        flag("incomplete_episode", res["actions_used"])
    if res["actions_after_end"]:
        flag("actions_after_termination", res["actions_after_end"])
    if res["invariant_failures"]:
        flag("oracle_invariant_failure", res["invariant_failures"][:5])
    if env_trace is not None:
        div = first_divergence(env_trace, res)
        if div is not None:
            flag("trace_mismatch", div)
    claims = submission.get("claims")
    if claims is not None:
        if type(claims) is not dict:
            flag("claims_malformed")
        else:
            for key in ("score", "cost"):
                if key in claims and claims[key] != res[key]:
                    flag("claim_mismatch", {"field": key, "claimed": claims[key], "oracle": res[key]})
            if "rewards" in claims and claims["rewards"] != res["rewards"]:
                bad = next((i for i, (x, y) in enumerate(zip(claims["rewards"], res["rewards"]))
                            if x != y), min(len(claims["rewards"]), len(res["rewards"])))
                flag("claim_mismatch", {"field": "rewards", "first_step": bad})
    verdict = REJECTED if any(i["code"] != "claim_mismatch" for i in issues) else ACCEPTED
    return _report(verdict, issues, res)


def first_divergence(trace, res):
    n = min(len(trace), len(res["chains"]))
    for k in range(n):
        if trace[k]["chain"] != res["chains"][k]:
            return {"step": k, "env_reward": trace[k].get("reward"), "oracle_reward": res["rewards"][k]}
    if len(trace) != len(res["chains"]):
        return {"step": n, "length_env": len(trace), "length_oracle": len(res["chains"])}
    return None


def summarize(res):
    st = res["steps"]
    return dict(
        steps=len(st), unserved_mwh=sum(x["unserved"] for x in st),
        shed_mwh=sum(x["shed"] for x in st), demand_mwh=sum(x["demand"] for x in st),
        cascade_steps=sum(1 for x in st if x["rounds"] > 0),
        lines_tripped=sum(x["tripped"] for x in st), max_islands=max([x["islands"] for x in st] or [1]),
        invalid_steps=sum(1 for x in st if not x["valid"]),
        blackout_steps=sum(1 for x in st if x["demand"] and x["unserved"] * 1000 >= S.COLLAPSE_PM * x["demand"]),
    )


def _report(verdict, issues, res=None):
    out = {"verdict": verdict, "issues": issues}
    if res is not None:
        out.update(score=res["score"], cost=res["cost"], reason=res["reason"],
                   collapsed=res["reason"] == "collapse", final_chain=res["final_chain"],
                   commitment=res["commitment"], metrics=summarize(res),
                   rewards=res["rewards"], chains=res["chains"], steps=res["steps"])
    return out


def strict(report):
    return report["verdict"] == ACCEPTED and not report["issues"]
