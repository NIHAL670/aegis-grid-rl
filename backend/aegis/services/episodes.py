"""Episode execution, frame construction, persistence and verification.

Frames are built ONLY from the agent-visible observation and the step info
(alarms, reward components) -- never from hidden env state. Unmetered lines
therefore have no flow in frames (as in the real control room).
"""

import time

from ..agents.registry import make_agent
from ..core import spec as S
from ..core.env import GridEnv
from ..core.scenario import hidden_seeds, public_static
from ..core.verifier import verify
from ..db import Episode, VerificationReport

FRAME_KEYS = ("line_status", "line_flow", "line_flow_valid", "line_overload", "line_repair",
              "gen_status", "gen_output", "bat_soc", "bus_load", "crews_available",
              "emissions_t", "collapse_count", "pending_fuel", "gen_fuel")


def make_frame(obs, reward=None, info=None):
    f = {k: list(obs[k]) if isinstance(obs[k], list) else obs[k] for k in FRAME_KEYS}
    f.update(
        t=obs["t"], hour=obs["hour"], day=obs["day"], cost_total=obs["cost_so_far"],
        load_total=sum(obs["bus_load"]), gen_total=sum(obs["gen_output"]),
        forecast_next=sum(obs["area_forecast"][a][0] for a in range(S.N_AREAS)),
        wind_forecast_next=sum(r[0] for r in obs["wind_forecast"]),
        reward=reward, step=None if info is None else info["t"],
    )
    if info is not None:
        f.update(valid=info["valid"], errors=info["errors"], components=info["components"],
                 unserved=info["unserved"], shed=info["shed"], cascade_rounds=info["cascade_rounds"],
                 islands=info["islands"], tripped=info["tripped"], reason=info["reason"])
    return f


def resolve_seed(settings, family, seed=None, hidden_set=None, hidden_index=None):
    """Public seed, or an HMAC-derived hidden seed (never returned to clients)."""
    if hidden_index is None:
        if type(seed) is not int or seed < 0 or seed >= 2 ** 64:
            raise ValueError("seed must be an int in [0, 2^64)")
        return seed
    if not settings.eval_key:
        raise PermissionError("hidden evaluation is disabled (AEGIS_EVAL_KEY not set)")
    if type(hidden_index) is not int or not 0 <= hidden_index < 10000:
        raise ValueError("hidden_index must be in [0, 10000)")
    return hidden_seeds(hidden_set or family, hidden_index + 1, settings.eval_key.encode())[hidden_index]


def run_headless(agent_name, seed, family, agent_seed=0, params=None):
    """Run a full episode with a trusted baseline agent (used by experiments)."""
    t0 = time.time()
    env = GridEnv()
    obs, info = env.reset(seed=seed, options={"family": family})
    agent = make_agent(agent_name, agent_seed, **(params or {}))
    agent.reset(obs, info["static"])
    frames = [make_frame(obs)]
    done = False
    while not done:
        obs, r, te, tr, inf = env.step(agent.act(obs))
        frames.append(make_frame(obs, r, inf))
        done = te or tr
    return dict(env=env, frames=frames, static=info["static"], wall=time.time() - t0)


def episode_record(env, frames, static, wall):
    tr = env.trace()
    return dict(actions=env.action_log(),
                trace=[dict(chain=x["chain"], reward=x["reward"]) for x in tr],
                frames=frames, static=static, steps=len(tr), env_score=env._st["score"],
                commitment=env.commitment(), final_chain=env.final_chain(), wall=wall)


def verify_record(rec, seed, family):
    sub = dict(env_version=S.ENV_VERSION, seed=seed, family=family, actions=rec["actions"],
               commitment=rec["commitment"])
    return verify(sub, env_trace=rec["trace"])


def persist_episode(db, rec, report, *, owner, source, agent, family, seed, hidden_set=None,
                    hidden_index=None, sim_id=None, experiment_id=None):
    m = report.get("metrics", {})
    hidden = hidden_index is not None
    ep = Episode(
        owner=owner, source=source, sim_id=sim_id, experiment_id=experiment_id, agent=agent,
        family=family, seed=None if hidden else str(seed), hidden_set=hidden_set if hidden else None,
        hidden_index=hidden_index, status="finished", steps=rec["steps"],
        reason=report.get("reason"), env_score=str(rec["env_score"]),
        verified_score=str(report["score"]) if "score" in report else None,
        verified_cost=str(report["cost"]) if "cost" in report else None,
        verdict=report["verdict"], collapsed=bool(report.get("collapsed")),
        unserved_mwh=m.get("unserved_mwh", 0), shed_mwh=m.get("shed_mwh", 0),
        demand_mwh=m.get("demand_mwh", 0), cascade_steps=m.get("cascade_steps", 0),
        lines_tripped=m.get("lines_tripped", 0), invalid_steps=m.get("invalid_steps", 0),
        wall_s=rec["wall"], commitment=rec["commitment"], final_chain=rec["final_chain"],
        actions=rec["actions"], trace=rec["trace"], frames=rec["frames"], static=rec["static"],
    )
    with db.Session() as s:
        s.add(ep)
        s.add(VerificationReport(requested_by="system", episode_id=ep.id, kind="episode",
                                 verdict=report["verdict"], issues=report["issues"],
                                 score=str(report.get("score")), details=report_details(report)))
        s.commit()
    return ep.id


def report_details(report):
    """Compact, client-safe verification details (no hidden state)."""
    d = {k: report.get(k) for k in ("reason", "cost", "final_chain", "commitment", "metrics", "collapsed")}
    d["rewards"] = report.get("rewards", [])
    d["chains"] = report.get("chains", [])
    d["steps"] = [dict(unserved=x["unserved"], shed=x["shed"], rounds=x["rounds"],
                       valid=x["valid"]) for x in report.get("steps", [])]
    return d


def episode_static(seed, family):
    from ..core.scenario import sample_scenario
    return public_static(sample_scenario(seed, family))
