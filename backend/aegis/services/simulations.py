"""Simulation session lifecycle (create / step / autoplay / pause / finish).

Each session owns its own GridEnv and agent instance: no mutable state is
shared between sessions (the only process-global cache memoizes pure
functions of PUBLIC topology). Steps of one session are serialized by a lock;
agent computation and env stepping run in worker threads.
"""

import asyncio
import time

import anyio

from ..agents.registry import AGENTS, make_agent
from ..core import spec as S
from ..core.canon import decode_action, encode_action
from ..core.env import GridEnv
from .episodes import (episode_record, make_frame, persist_episode, resolve_seed,
                       verify_record)

EXTERNAL = "external"


class SimError(Exception):
    def __init__(self, status, msg, extra=None):
        super().__init__(msg)
        self.status, self.msg, self.extra = status, msg, extra or {}


class Session:
    def __init__(self, sid, owner, agent_name, family, seed, hidden_set, hidden_index, speed):
        self.id = sid
        self.owner = owner
        self.agent_name = agent_name
        self.family = family
        self._seed = seed  # server-side only; never serialized for hidden runs
        self.hidden_set = hidden_set
        self.hidden_index = hidden_index
        self.speed = speed
        self.status = "created"
        self.frames = []
        self.env = GridEnv()
        self.agent = None
        self.static = None
        self.obs = None
        self.lock = asyncio.Lock()
        self.task = None
        self.error = None
        self.episode_id = None
        self.verification = None
        self.created_at = time.time()
        self.t0 = None

    @property
    def hidden(self):
        return self.hidden_index is not None

    @property
    def done(self):
        return self.env._st is not None and self.env._st["done"]

    def summary(self):
        last = self.frames[-1] if self.frames else {}
        return dict(
            id=self.id, owner=self.owner, agent=self.agent_name, family=self.family,
            seed=None if self.hidden else self._seed, hidden_seed=self.hidden,
            hidden_set=self.hidden_set if self.hidden else None,
            hidden_index=self.hidden_index, status=self.status, speed=self.speed,
            t=last.get("t", 0), horizon=S.T, cost_total=last.get("cost_total", 0),
            frames=len(self.frames), episode_id=self.episode_id,
            verification=self.verification, error=self.error,
            external=self.agent_name == EXTERNAL, created_at=self.created_at,
        )


class SimulationManager:
    def __init__(self, db, bus, settings, runtime):
        self.db, self.bus, self.settings, self.runtime = db, bus, settings, runtime
        self.sessions = {}

    # ---------------------------------------------------------- access
    def get(self, sid, principal):
        s = self.sessions.get(sid)
        if s is None:
            raise SimError(404, "simulation not found")
        if principal.role == "agent":
            if principal.sim != sid:
                raise SimError(403, "agent token not valid for this simulation")
        elif not principal.is_admin and s.owner != principal.name:
            raise SimError(404, "simulation not found")  # do not reveal others' sessions
        return s

    def list(self, principal):
        return [s.summary() for s in self.sessions.values()
                if principal.is_admin or s.owner == principal.name]

    # -------------------------------------------------------- lifecycle
    async def create(self, principal, agent, family, seed=None, hidden_set=None,
                     hidden_index=None, speed=None, params=None):
        live = [s for s in self.sessions.values() if s.status in ("created", "running", "paused")]
        if len(live) >= self.runtime.get("max_sessions"):
            raise SimError(429, "too many active simulations")
        if agent != EXTERNAL and agent not in AGENTS:
            raise SimError(422, "unknown agent")
        from ..core.scenario import all_families
        if family not in all_families():
            raise SimError(422, "unknown family/scenario")
        try:
            real_seed = resolve_seed(self.settings, family, seed, hidden_set, hidden_index)
        except PermissionError as e:
            raise SimError(403, str(e))
        except ValueError as e:
            raise SimError(422, str(e))
        speed = speed or self.runtime.get("default_speed")
        speed = max(0.2, min(float(speed), float(self.runtime.get("max_speed"))))
        from ..db import new_id
        s = Session(new_id(), principal.name, agent, family, real_seed, hidden_set,
                    hidden_index, speed)
        obs, info = await anyio.to_thread.run_sync(
            lambda: s.env.reset(seed=real_seed, options={"family": family}))
        s.obs, s.static = obs, info["static"]
        if agent != EXTERNAL:
            s.agent = make_agent(agent, 0, **(params or {}))
            s.agent.reset(obs, s.static)
        s.frames.append(make_frame(obs))
        self.sessions[s.id] = s
        return s

    async def step(self, s, action=None, strict=True):
        async with s.lock:
            if s.done or s.status in ("finished", "stopped", "error"):
                raise SimError(409, "episode already finished")
            if action is None:
                if s.agent is None:
                    raise SimError(409, "external simulation requires an action")
                action = await anyio.to_thread.run_sync(s.agent.act, s.obs)
            elif strict:
                text = encode_action(action, S.MAX_ACTION_BYTES)
                errs = ["E_UNENCODABLE"] if text is None else s.env._validate(decode_action(text))[1]
                if errs:
                    raise SimError(422, "invalid action", {"errors": errs})
            if s.t0 is None:
                s.t0 = time.time()
            obs, r, te, tr, info = await anyio.to_thread.run_sync(s.env.step, action)
            s.obs = obs
            frame = make_frame(obs, r, info)
            s.frames.append(frame)
            if s.status == "created":
                s.status = "paused"
            await self.bus.publish("sim:" + s.id, {"type": "frame", "frame": frame})
            if te or tr:
                await self._finish(s)
            return frame

    async def _finish(self, s):
        s.status = "verifying"
        await self.bus.publish("sim:" + s.id, {"type": "status", "status": s.status})

        def work():
            rec = episode_record(s.env, s.frames, s.static, time.time() - (s.t0 or time.time()))
            report = verify_record(rec, s._seed, s.family)
            eid = persist_episode(self.db, rec, report, owner=s.owner, source="simulation",
                                  agent=s.agent_name, family=s.family, seed=s._seed,
                                  hidden_set=s.hidden_set, hidden_index=s.hidden_index, sim_id=s.id)
            return eid, report
        try:
            eid, report = await anyio.to_thread.run_sync(work)
            s.episode_id = eid
            s.verification = dict(verdict=report["verdict"], score=report.get("score"),
                                  issues=[i["code"] for i in report["issues"]],
                                  env_score=s.env._st["score"])
            s.status = "finished"
        except Exception as e:  # pragma: no cover - surfaced to clients
            s.status, s.error = "error", repr(e)
        await self.bus.publish("sim:" + s.id, {"type": "finished", "summary": s.summary()})

    async def start(self, s, speed=None):
        if s.agent is None:
            raise SimError(409, "external simulations are stepped by their agent")
        if s.status in ("finished", "verifying", "error", "stopped"):
            raise SimError(409, "episode already finished")
        if speed:
            s.speed = max(0.2, min(float(speed), float(self.runtime.get("max_speed"))))
        if s.task and not s.task.done():
            return
        s.status = "running"
        await self.bus.publish("sim:" + s.id, {"type": "status", "status": s.status})
        s.task = asyncio.create_task(self._autoplay(s))

    async def _autoplay(self, s):
        try:
            while s.status == "running" and not s.done:
                t_start = time.time()
                await self.step(s)
                delay = max(0.0, 1.0 / s.speed - (time.time() - t_start))
                await asyncio.sleep(delay)
        except SimError:
            pass
        except Exception as e:  # pragma: no cover
            s.status, s.error = "error", repr(e)
            await self.bus.publish("sim:" + s.id, {"type": "status", "status": "error", "error": s.error})

    async def pause(self, s):
        if s.status == "running":
            s.status = "paused"
            await self.bus.publish("sim:" + s.id, {"type": "status", "status": s.status})

    async def stop(self, s):
        if s.task and not s.task.done():
            s.status = "stopped"
            s.task.cancel()
        elif s.status not in ("finished", "error"):
            s.status = "stopped"
        await self.bus.publish("sim:" + s.id, {"type": "status", "status": s.status})

    async def delete(self, s):
        await self.stop(s)
        self.sessions.pop(s.id, None)

    async def shutdown(self):
        for s in list(self.sessions.values()):
            if s.task and not s.task.done():
                s.task.cancel()
