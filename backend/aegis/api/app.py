"""AEGIS REST + WebSocket API (versioned under /api/v1)."""

import asyncio
import time
from contextlib import asynccontextmanager
from typing import Any, Literal

import anyio
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .. import __version__
from ..agents.registry import catalog
from ..config import Settings, get_settings
from ..core import spec as S
from ..core.canon import canonical_json, sha256_hex
from ..core.env import GridEnv
from ..core import oracle
from ..core.scenario import (FAMILIES, adversarial_catalog, all_families, public_static,
                             sample_scenario)
from ..core.verifier import verify
from ..db import Database, Episode, Experiment, VerificationReport
from ..security import (Principal, authenticate_key, current_principal, issue_token, require,
                        ws_principal)
from ..services import analytics
from ..services.bus import make_bus
from ..services.episodes import report_details, resolve_seed
from ..services.experiments import ExperimentManager
from ..services.runtime import RuntimeConfig
from ..services.simulations import EXTERNAL, SimError, SimulationManager

RESEARCH = ("admin", "researcher")
VERIFY = ("admin", "verifier")
READ = ("admin", "researcher", "verifier")


# ----------------------------------------------------------------- schemas
class TokenIn(BaseModel):
    api_key: str = Field(min_length=1, max_length=512)


class SimCreate(BaseModel):
    agent: str = Field(description="baseline agent name or 'external'")
    family: str = "train"
    seed: int | None = Field(default=None, ge=0, lt=2 ** 64)
    hidden_index: int | None = Field(default=None, ge=0, lt=10000)
    hidden_set: str | None = None
    speed: float | None = Field(default=None, gt=0)
    params: dict[str, Any] | None = None


class RunIn(BaseModel):
    speed: float | None = Field(default=None, gt=0)


class ActionIn(BaseModel):
    action: Any
    strict: bool = True


class HiddenSpec(BaseModel):
    n: int = Field(ge=1, le=500)
    set: str | None = None


class ExperimentIn(BaseModel):
    name: str = Field(default="experiment", max_length=200)
    agents: list[str] = Field(min_length=1)
    families: list[str] = Field(min_length=1)
    seeds: list[int] | None = None
    hidden: HiddenSpec | None = None


class SubmissionIn(BaseModel):
    submission: dict[str, Any]


class ConfigIn(BaseModel):
    changes: dict[str, Any]


# ------------------------------------------------------------------- app
def create_app(settings: Settings | None = None):
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app):
        db = Database(settings.database_url)
        bus = make_bus(settings.redis_url)
        runtime = RuntimeConfig(db)
        app.state.db, app.state.bus, app.state.runtime = db, bus, runtime
        app.state.sims = SimulationManager(db, bus, settings, runtime)
        app.state.exps = ExperimentManager(db, bus, settings, runtime)
        app.state.exps.bind_loop(asyncio.get_running_loop())
        app.state.started = time.time()
        yield
        await app.state.sims.shutdown()
        await bus.close()

    app = FastAPI(title="AEGIS API", version=__version__, lifespan=lifespan,
                  description="Research-grade RL power-grid simulation and verification platform.")
    app.state.settings = settings
    app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
                       allow_credentials=False, allow_methods=["*"], allow_headers=["*"])

    @app.exception_handler(SimError)
    async def _sim_err(request, exc: SimError):
        return JSONResponse({"detail": exc.msg, **exc.extra}, status_code=exc.status)

    r = APIRouter(prefix="/api/v1")

    def st(request_app=app):
        return request_app.state

    # --------------------------------------------------------- public
    @r.get("/health")
    async def health():
        s = st()
        out = {"status": "ok", "version": __version__, "env_version": S.ENV_VERSION}
        try:
            await anyio.to_thread.run_sync(s.db.ping)
            out["database"] = "ok"
        except Exception as e:  # pragma: no cover
            out["database"], out["status"] = "error: %s" % type(e).__name__, "degraded"
        try:
            await s.bus.ping()
            out["event_bus"] = "ok"
        except Exception as e:  # pragma: no cover
            out["event_bus"], out["status"] = "error: %s" % type(e).__name__, "degraded"
        return out

    @r.post("/auth/token")
    async def token(body: TokenIn):
        p = authenticate_key(body.api_key, settings)
        if p is None:
            raise HTTPException(401, "invalid API key")
        return {"access_token": issue_token(p, settings), "token_type": "bearer", "role": p.role, "name": p.name,
                "expires_in": settings.jwt_ttl_minutes * 60}

    @r.get("/auth/me")
    async def me(p: Principal = Depends(current_principal)):
        return {"name": p.name, "role": p.role, "sim": p.sim}

    # --------------------------------------------------------- system
    @r.get("/system/info")
    async def system_info(p: Principal = Depends(require(*READ))):
        s = st()
        with s.db.Session() as ses:
            counts = dict(episodes=ses.query(Episode).count(), experiments=ses.query(Experiment).count(),
                          verification_reports=ses.query(VerificationReport).count())
        return dict(
            version=__version__, env_id=S.ENV_ID, env_version=S.ENV_VERSION,
            database_backend=s.db.backend, event_bus_backend=s.bus.backend,
            experiment_workers=settings.experiment_workers,
            hidden_eval_enabled=bool(settings.eval_key), insecure_defaults=settings.insecure_defaults,
            uptime_s=time.time() - s.started, active_simulations=len(
                [x for x in s.sims.sessions.values() if x.status in ("created", "running", "paused")]),
            counts=counts,
            env=dict(horizon=S.T, n_bus=S.N_BUS, n_line=S.N_LINE, n_gen=S.N_GEN, n_bat=S.N_BAT,
                     n_crew=S.N_CREW, families=list(FAMILIES), adversarial=len(adversarial_catalog()),
                     voll=S.VOLL, shed_cost=S.SHED_COST),
        )

    @r.get("/system/config")
    async def get_config(p: Principal = Depends(require(*READ))):
        return {"settings": st().runtime.all(), "editable": p.is_admin}

    @r.put("/system/config")
    async def put_config(body: ConfigIn, p: Principal = Depends(require("admin"))):
        try:
            return {"settings": st().runtime.update(body.changes), "editable": True}
        except ValueError as e:
            raise HTTPException(422, {"errors": e.args[0]})

    # ------------------------------------------------- catalog & topology
    @r.get("/agents")
    async def agents(p: Principal = Depends(require(*READ))):
        return catalog()

    @r.get("/scenarios")
    async def scenarios(p: Principal = Depends(require(*READ))):
        return dict(families=[dict(name="train", description="Public development distribution."),
                              dict(name="test", description="Shifted distribution: higher demand, more attacks, older equipment.")],
                    adversarial=adversarial_catalog())

    @r.get("/topology/{seed}")
    async def topology(seed: int, p: Principal = Depends(require(*READ))):
        if not 0 <= seed < 2 ** 64:
            raise HTTPException(422, "bad seed")
        return await anyio.to_thread.run_sync(lambda: public_static(sample_scenario(seed, "train")))

    @r.get("/spaces")
    async def spaces(p: Principal = Depends(current_principal)):
        env = GridEnv()
        def desc(space):
            out = {}
            for k, sp in space.spaces.items():
                d = {"type": type(sp).__name__, "shape": list(getattr(sp, "shape", ()) or ())}
                if hasattr(sp, "nvec"):
                    d["nvec"] = [int(x) for x in sp.nvec]
                else:
                    d["low"], d["high"] = int(sp.low.min()), int(sp.high.max())
                out[k] = d
            return out
        return {"observation": desc(env.observation_space), "action": desc(env.action_space)}

    # ----------------------------------------------------- simulations
    @r.post("/simulations", status_code=201)
    async def create_sim(body: SimCreate, p: Principal = Depends(require(*RESEARCH))):
        if body.hidden_index is None and body.seed is None:
            raise HTTPException(422, "provide seed or hidden_index")
        s = await st().sims.create(p, body.agent, body.family, body.seed, body.hidden_set,
                                   body.hidden_index, body.speed, body.params)
        return {**s.summary(), "static": s.static}

    @r.get("/simulations")
    async def list_sims(p: Principal = Depends(require(*RESEARCH))):
        return st().sims.list(p)

    @r.get("/simulations/{sid}")
    async def get_sim(sid: str, p: Principal = Depends(require(*RESEARCH))):
        s = st().sims.get(sid, p)
        return {**s.summary(), "static": s.static}

    @r.get("/simulations/{sid}/frames")
    async def sim_frames(sid: str, since: int = Query(0, ge=0), p: Principal = Depends(require(*RESEARCH))):
        s = st().sims.get(sid, p)
        return {"frames": s.frames[since:], "next": len(s.frames), "status": s.status}

    @r.get("/simulations/{sid}/observation")
    async def sim_obs(sid: str, p: Principal = Depends(require("admin", "researcher", "agent"))):
        s = st().sims.get(sid, p)
        return {"observation": s.obs, "done": s.done, "status": s.status,
                "static": s.static if p.role == "agent" else None}

    @r.post("/simulations/{sid}/step")
    async def sim_step(sid: str, p: Principal = Depends(require(*RESEARCH))):
        s = st().sims.get(sid, p)
        return await st().sims.step(s)

    @r.post("/simulations/{sid}/action")
    async def sim_action(sid: str, body: ActionIn, p: Principal = Depends(require("admin", "researcher", "agent"))):
        s = st().sims.get(sid, p)
        if s.agent_name != EXTERNAL:
            raise HTTPException(409, "simulation is driven by baseline agent '%s'" % s.agent_name)
        return await st().sims.step(s, action=body.action, strict=body.strict)

    @r.post("/simulations/{sid}/start")
    async def sim_start(sid: str, body: RunIn | None = None, p: Principal = Depends(require(*RESEARCH))):
        s = st().sims.get(sid, p)
        await st().sims.start(s, body.speed if body else None)
        return s.summary()

    @r.post("/simulations/{sid}/pause")
    async def sim_pause(sid: str, p: Principal = Depends(require(*RESEARCH))):
        s = st().sims.get(sid, p)
        await st().sims.pause(s)
        return s.summary()

    @r.post("/simulations/{sid}/stop")
    async def sim_stop(sid: str, p: Principal = Depends(require(*RESEARCH))):
        s = st().sims.get(sid, p)
        await st().sims.stop(s)
        return s.summary()

    @r.delete("/simulations/{sid}", status_code=204)
    async def sim_delete(sid: str, p: Principal = Depends(require(*RESEARCH))):
        s = st().sims.get(sid, p)
        await st().sims.delete(s)

    @r.post("/simulations/{sid}/agent-token")
    async def agent_token(sid: str, p: Principal = Depends(require(*RESEARCH))):
        s = st().sims.get(sid, p)
        if s.agent_name != EXTERNAL:
            raise HTTPException(409, "agent tokens are only issued for external simulations")
        tok = issue_token(Principal(name="agent:" + sid[:8], role="agent", sim=sid), settings, ttl_minutes=120)
        return {"access_token": tok, "token_type": "bearer", "role": "agent", "sim": sid}

    # ------------------------------------------------------ experiments
    @r.post("/experiments", status_code=201)
    async def create_exp(body: ExperimentIn, p: Principal = Depends(require(*RESEARCH))):
        payload = body.model_dump()
        if not payload.get("hidden"):
            payload.pop("hidden", None)
            if not payload.get("seeds"):
                raise HTTPException(422, "provide seeds or hidden")
        try:
            eid = await anyio.to_thread.run_sync(st().exps.create, p, payload)
        except PermissionError as e:
            raise HTTPException(403, str(e))
        except ValueError as e:
            raise HTTPException(422, str(e))
        return await get_exp(eid, p)

    @r.get("/experiments")
    async def list_exps(p: Principal = Depends(require(*READ))):
        with st().db.Session() as ses:
            q = ses.query(Experiment).order_by(Experiment.created_at.desc())
            if p.role == "researcher":
                q = q.filter(Experiment.owner == p.name)
            return [_exp_json(e) for e in q.limit(200).all()]

    @r.get("/experiments/{eid}")
    async def get_exp(eid: str, p: Principal = Depends(require(*READ))):
        with st().db.Session() as ses:
            e = ses.get(Experiment, eid)
            if e is None or (p.role == "researcher" and e.owner != p.name):
                raise HTTPException(404, "experiment not found")
            out = _exp_json(e)
        out["summary"] = await anyio.to_thread.run_sync(analytics.summary, st().db, eid)
        return out

    @r.post("/experiments/{eid}/cancel")
    async def cancel_exp(eid: str, p: Principal = Depends(require(*RESEARCH))):
        await get_exp(eid, p)
        st().exps.cancel(eid)
        return {"ok": True}

    # -------------------------------------------------------- episodes
    def _episode_or_404(ses, eid, p):
        e = ses.get(Episode, eid)
        if e is None or (p.role == "researcher" and e.owner != p.name):
            raise HTTPException(404, "episode not found")
        return e

    @r.get("/episodes")
    async def list_episodes(agent: str | None = None, family: str | None = None,
                            experiment_id: str | None = None, limit: int = Query(100, ge=1, le=1000),
                            offset: int = Query(0, ge=0), p: Principal = Depends(require(*READ))):
        with st().db.Session() as ses:
            q = ses.query(Episode).order_by(Episode.created_at.desc())
            if p.role == "researcher":
                q = q.filter(Episode.owner == p.name)
            if agent:
                q = q.filter(Episode.agent == agent)
            if family:
                q = q.filter(Episode.family == family)
            if experiment_id:
                q = q.filter(Episode.experiment_id == experiment_id)
            total = q.count()
            return {"total": total, "items": [_ep_json(e) for e in q.offset(offset).limit(limit).all()]}

    @r.get("/episodes/{eid}")
    async def get_episode(eid: str, p: Principal = Depends(require(*READ))):
        with st().db.Session() as ses:
            e = _episode_or_404(ses, eid, p)
            out = _ep_json(e)
            out["static"] = e.static
            out["frame_count"] = len(e.frames)
            return out

    @r.get("/episodes/{eid}/frames")
    async def episode_frames(eid: str, start: int = Query(0, ge=0), end: int | None = Query(None, ge=0),
                             p: Principal = Depends(require(*READ))):
        with st().db.Session() as ses:
            e = _episode_or_404(ses, eid, p)
            fr = e.frames[start:end]
            acts = e.actions
        for f in fr:
            k = f.get("step")
            f["action"] = acts[k] if k is not None and k < len(acts) else None
        return {"frames": fr, "start": start, "total": len(e.frames)}

    @r.get("/episodes/{eid}/export")
    async def export_episode(eid: str, p: Principal = Depends(require(*READ))):
        with st().db.Session() as ses:
            e = _episode_or_404(ses, eid, p)
            body = {"format": "aegis-episode/1", "env_version": S.ENV_VERSION, "family": e.family,
                    "seed": int(e.seed) if e.seed is not None else None,
                    "hidden_seed": e.hidden_index is not None, "commitment": e.commitment,
                    "actions": e.actions, "trace": e.trace, "final_chain": e.final_chain,
                    "agent": e.agent}
        text = canonical_json(body)
        return {"episode": body, "sha256": sha256_hex(text), "bytes": len(text)}

    # ---------------------------------------------------- verification
    def _seed_for(e):
        if e.hidden_index is None:
            return int(e.seed)
        return resolve_seed(settings, e.family, None, e.hidden_set, e.hidden_index)

    def _save_report(ses, p, kind, report, episode_id=None, extra=None):
        det = report_details(report) if "score" in report else {}
        if extra:
            det.update(extra)
        vr = VerificationReport(requested_by=p.name, episode_id=episode_id, kind=kind,
                                verdict=report["verdict"], issues=report["issues"],
                                score=str(report.get("score")) if report.get("score") is not None else None,
                                details=det)
        ses.add(vr)
        ses.commit()
        return _vr_json(vr, full=True)

    @r.post("/verification/episodes/{eid}")
    async def verify_episode(eid: str, p: Principal = Depends(require(*VERIFY))):
        with st().db.Session() as ses:
            e = _episode_or_404(ses, eid, p)
            try:
                seed = _seed_for(e)
            except PermissionError as ex:
                raise HTTPException(403, str(ex))
            sub = {"env_version": S.ENV_VERSION, "seed": seed, "family": e.family,
                   "actions": e.actions, "commitment": e.commitment,
                   "claims": {"score": int(e.env_score)} if e.env_score is not None else None}
            trace = e.trace
            report = await anyio.to_thread.run_sync(lambda: verify(sub, env_trace=trace))
            return _save_report(ses, p, "episode", report, eid)

    @r.post("/verification/episodes/{eid}/determinism")
    async def determinism(eid: str, p: Principal = Depends(require(*VERIFY))):
        with st().db.Session() as ses:
            e = _episode_or_404(ses, eid, p)
            try:
                seed = _seed_for(e)
            except PermissionError as ex:
                raise HTTPException(403, str(ex))
            actions, trace, family = e.actions, e.trace, e.family

            def run():
                env = GridEnv()
                env.reset(seed=seed, options={"family": family})
                for a in actions:
                    env.step(None if a is None else __import__("json").loads(a))
                rerun = [x["chain"] for x in env.trace()]
                o1 = oracle.replay(actions, seed=seed, family=family)
                o2 = oracle.replay(actions, seed=seed, family=family)
                stored = [x["chain"] for x in trace]
                checks = dict(env_rerun_matches_stored=rerun == stored,
                              oracle_repeat_identical=o1["chains"] == o2["chains"],
                              oracle_matches_env=o1["chains"] == stored,
                              invariant_failures=len(o1["invariant_failures"]))
                ok = all(v for k, v in checks.items() if k != "invariant_failures") and not checks["invariant_failures"]
                report = {"verdict": "accepted" if ok else "rejected",
                          "issues": [] if ok else [{"code": "nondeterminism", "detail": checks}],
                          "score": o1["score"]}
                return report, checks
            report, checks = await anyio.to_thread.run_sync(run)
            return _save_report(ses, p, "determinism", report, eid, {"checks": checks})

    @r.post("/verification/submit")
    async def verify_submission(body: SubmissionIn, p: Principal = Depends(require(*VERIFY))):
        sub = body.submission
        if sub.get("hidden_seed") or sub.get("seed") is None:
            raise HTTPException(422, "hidden-seed episodes can only be verified by episode id")
        report = await anyio.to_thread.run_sync(lambda: verify(sub, env_trace=sub.get("trace")))
        with st().db.Session() as ses:
            return _save_report(ses, p, "submission", report)

    @r.get("/verification/reports")
    async def list_reports(episode_id: str | None = None, limit: int = Query(100, ge=1, le=500),
                           p: Principal = Depends(require(*READ))):
        with st().db.Session() as ses:
            q = ses.query(VerificationReport).order_by(VerificationReport.created_at.desc())
            if episode_id:
                q = q.filter(VerificationReport.episode_id == episode_id)
            return [_vr_json(v) for v in q.limit(limit).all()]

    @r.get("/verification/reports/{rid}")
    async def get_report(rid: str, p: Principal = Depends(require(*READ))):
        with st().db.Session() as ses:
            v = ses.get(VerificationReport, rid)
            if v is None:
                raise HTTPException(404, "report not found")
            return _vr_json(v, full=True)

    # ------------------------------------------------------- analytics
    @r.get("/analytics/overview")
    async def overview(p: Principal = Depends(require(*READ))):
        def work():
            with st().db.Session() as ses:
                eps = ses.query(Episode).order_by(Episode.created_at.desc())
                recent = [_ep_json(e) for e in eps.limit(10).all()]
                n_ep = ses.query(Episode).count()
                acc = ses.query(Episode).filter(Episode.verdict == "accepted").count()
                n_exp = ses.query(Experiment).count()
                running = ses.query(Experiment).filter(Experiment.status == "running").count()
                n_rep = ses.query(VerificationReport).count()
                rej = ses.query(VerificationReport).filter(VerificationReport.verdict == "rejected").count()
            return dict(episodes=n_ep, accepted_episodes=acc, experiments=n_exp, running_experiments=running,
                        verification_reports=n_rep, rejected_reports=rej, recent=recent,
                        leaderboard=analytics.leaderboard(st().db))
        out = await anyio.to_thread.run_sync(work)
        out["active_simulations"] = len([x for x in st().sims.sessions.values()
                                         if x.status in ("created", "running", "paused")])
        return out

    @r.get("/analytics/summary")
    async def summary(experiment_id: str | None = None, group: Literal["family", "coarse"] = "family",
                      p: Principal = Depends(require(*READ))):
        return await anyio.to_thread.run_sync(analytics.summary, st().db, experiment_id, group)

    @r.get("/analytics/scenarios")
    async def scenario_matrix(experiment_id: str | None = None, p: Principal = Depends(require(*READ))):
        return await anyio.to_thread.run_sync(analytics.scenario_matrix, st().db, experiment_id)

    @r.get("/analytics/leaderboard")
    async def leaderboard(family_prefix: str | None = None, p: Principal = Depends(require(*READ))):
        return await anyio.to_thread.run_sync(analytics.leaderboard, st().db, family_prefix)

    @r.get("/analytics/paired")
    async def paired(a: str, b: str, experiment_id: str | None = None, p: Principal = Depends(require(*READ))):
        return await anyio.to_thread.run_sync(analytics.paired, st().db, a, b, experiment_id)

    # ------------------------------------------------------ websockets
    @r.websocket("/ws/simulations/{sid}")
    async def ws_sim(ws: WebSocket, sid: str, since: int = 0):
        p = ws_principal(ws)
        if p is None or p.role not in RESEARCH:
            await ws.close(code=4401)
            return
        try:
            s = st().sims.get(sid, p)
        except SimError:
            await ws.close(code=4404)
            return
        await ws.accept()
        bus = st().bus
        q = await bus.subscribe("sim:" + sid)
        try:
            # subscribe BEFORE sending the backlog so no frame can fall in the gap;
            # live frames already covered by the backlog are dropped by `t`
            await ws.send_json({"type": "hello", "summary": s.summary()})
            last_t = -1
            for f in s.frames[max(0, since):]:
                await ws.send_json({"type": "frame", "frame": f})
                last_t = f["t"]
            while True:
                try:
                    msg = await asyncio.wait_for(q.get(), timeout=15)
                except asyncio.TimeoutError:
                    await ws.send_json({"type": "ping", "t": time.time()})
                    continue
                if msg["type"] == "frame":
                    if msg["frame"]["t"] <= last_t:
                        continue
                    last_t = msg["frame"]["t"]
                await ws.send_json(msg)
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            await bus.unsubscribe("sim:" + sid, q)

    @r.websocket("/ws/experiments/{eid}")
    async def ws_exp(ws: WebSocket, eid: str):
        p = ws_principal(ws)
        if p is None or p.role not in READ:
            await ws.close(code=4401)
            return
        await ws.accept()
        q = await st().bus.subscribe("exp:" + eid)
        try:
            with st().db.Session() as ses:
                e = ses.get(Experiment, eid)
                if e is not None:
                    await ws.send_json({"type": "progress", **_exp_json(e)})
            while True:
                try:
                    msg = await asyncio.wait_for(q.get(), timeout=15)
                except asyncio.TimeoutError:
                    await ws.send_json({"type": "ping"})
                    continue
                await ws.send_json(msg)
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            await st().bus.unsubscribe("exp:" + eid, q)

    app.include_router(r)
    if settings.static_dir:
        mount_spa(app, settings.static_dir)
    return app


def mount_spa(app, static_dir):
    """Serve the built single-page app from the API process (one-port hosts).

    Registered after every API route, so it can never shadow one. Hashed build
    assets are served from /assets; any other existing file inside the build
    directory is served as-is; everything else falls back to index.html for
    client-side routing. Unknown /api paths still return a JSON 404, and paths
    resolving outside the build directory are never served.
    """
    import os
    from fastapi.responses import FileResponse
    from fastapi.staticfiles import StaticFiles

    root = os.path.realpath(static_dir)
    index = os.path.join(root, "index.html")
    if not os.path.isfile(index):
        raise RuntimeError("AEGIS_STATIC_DIR has no index.html: %s" % root)
    assets = os.path.join(root, "assets")
    if os.path.isdir(assets):
        app.mount("/assets", StaticFiles(directory=assets), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str):
        if path == "api" or path.startswith("api/"):
            raise HTTPException(404, "not found")
        candidate = os.path.realpath(os.path.join(root, path))
        if path and candidate.startswith(root + os.sep) and os.path.isfile(candidate):
            return FileResponse(candidate)
        return FileResponse(index, headers={"Cache-Control": "no-cache"})


def iso(d):
    """ISO-8601 with an explicit UTC offset (SQLite returns naive datetimes)."""
    if d is None:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=__import__("datetime").timezone.utc)
    return d.isoformat()


def _exp_json(e):
    return dict(id=e.id, owner=e.owner, name=e.name, config=e.config, status=e.status, total=e.total,
                done=e.done, failed=e.failed, error=e.error,
                created_at=iso(e.created_at), finished_at=iso(e.finished_at))


def _ep_json(e):
    return dict(id=e.id, owner=e.owner, source=e.source, sim_id=e.sim_id, experiment_id=e.experiment_id,
                agent=e.agent, family=e.family, seed=int(e.seed) if e.seed is not None else None,
                hidden_seed=e.hidden_index is not None, steps=e.steps, reason=e.reason,
                verified_score=int(e.verified_score) if e.verified_score is not None else None,
                verified_cost=int(e.verified_cost) if e.verified_cost is not None else None,
                verdict=e.verdict, collapsed=e.collapsed, unserved_mwh=e.unserved_mwh,
                shed_mwh=e.shed_mwh, demand_mwh=e.demand_mwh, cascade_steps=e.cascade_steps,
                lines_tripped=e.lines_tripped, invalid_steps=e.invalid_steps, wall_s=e.wall_s,
                final_chain=e.final_chain, created_at=iso(e.created_at))


def _vr_json(v, full=False):
    out = dict(id=v.id, episode_id=v.episode_id, kind=v.kind, verdict=v.verdict, issues=v.issues,
               score=int(v.score) if v.score not in (None, "None") else None, requested_by=v.requested_by,
               created_at=iso(v.created_at))
    if full:
        out["details"] = v.details
    return out
