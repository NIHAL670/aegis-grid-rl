"""Batch experiments: agents x families x seeds, executed in worker processes.

Every episode is verified by the oracle inside the worker; the parent process
persists results and publishes progress on the event bus.
"""

import asyncio
import concurrent.futures as cf
import multiprocessing as mp
import threading

from ..db import Experiment, utcnow
from .episodes import (episode_record, persist_episode, resolve_seed, run_headless,
                       verify_record)


def _run_task(args):
    agent, seed, family = args
    out = run_headless(agent, seed, family)
    rec = episode_record(out["env"], out["frames"], out["static"], out["wall"])
    report = verify_record(rec, seed, family)
    report.pop("chains", None)
    return rec, report


class ExperimentManager:
    def __init__(self, db, bus, settings, runtime):
        self.db, self.bus, self.settings, self.runtime = db, bus, settings, runtime
        self.loop = None
        self._cancel = {}
        self._threads = {}

    def bind_loop(self, loop):
        self.loop = loop

    def plan(self, body):
        from ..agents.registry import AGENTS
        from ..core.scenario import all_families
        agents, fams = body["agents"], body["families"]
        if not agents or any(a not in AGENTS for a in agents):
            raise ValueError("unknown or empty agent list")
        if not fams or any(f not in all_families() for f in fams):
            raise ValueError("unknown or empty family list")
        tasks = []
        if body.get("hidden"):
            n = int(body["hidden"]["n"])
            for f in fams:
                for i in range(n):
                    seed = resolve_seed(self.settings, f, None, body["hidden"].get("set") or f, i)
                    for a in agents:
                        tasks.append((a, seed, f, i))
        else:
            seeds = body["seeds"]
            if not seeds or any(type(s) is not int or not 0 <= s < 2 ** 64 for s in seeds):
                raise ValueError("seeds must be a non-empty list of ints")
            for f in fams:
                for s in seeds:
                    for a in agents:
                        tasks.append((a, s, f, None))
        limit = self.runtime.get("max_experiment_episodes")
        if len(tasks) > limit:
            raise ValueError("experiment too large (%d > %d episodes)" % (len(tasks), limit))
        return tasks

    def create(self, principal, body):
        tasks = self.plan(body)
        public_cfg = {k: v for k, v in body.items() if k != "hidden"}
        if body.get("hidden"):
            public_cfg["hidden"] = {"set": body["hidden"].get("set"), "n": body["hidden"]["n"]}
        with self.db.Session() as s:
            ex = Experiment(owner=principal.name, name=body.get("name") or "experiment",
                            config=public_cfg, status="running", total=len(tasks))
            s.add(ex)
            s.commit()
        self._cancel[ex.id] = threading.Event()
        th = threading.Thread(target=self._run, args=(ex.id, principal.name, tasks, body), daemon=True)
        self._threads[ex.id] = th
        th.start()
        return ex.id

    def cancel(self, eid):
        ev = self._cancel.get(eid)
        if ev:
            ev.set()

    def _publish(self, eid, msg):
        if self.loop is not None and self.loop.is_running():
            asyncio.run_coroutine_threadsafe(self.bus.publish("exp:" + eid, msg), self.loop)

    def _update(self, eid, **kw):
        with self.db.Session() as s:
            ex = s.get(Experiment, eid)
            for k, v in kw.items():
                setattr(ex, k, v)
            s.commit()
            return dict(id=ex.id, status=ex.status, done=ex.done, failed=ex.failed, total=ex.total)

    def _run(self, eid, owner, tasks, body):
        workers = int(self.settings.experiment_workers)
        hidden_set = (body.get("hidden") or {}).get("set")
        done = failed = 0
        cancel = self._cancel[eid]

        def record(task, result):
            nonlocal done, failed
            agent, seed, fam, hidx = task
            try:
                rec, report = result
                persist_episode(self.db, rec, report, owner=owner, source="experiment",
                                agent=agent, family=fam, seed=seed,
                                hidden_set=(hidden_set or fam) if hidx is not None else None,
                                hidden_index=hidx, experiment_id=eid)
                done += 1
            except Exception:
                failed += 1
            self._publish(eid, {"type": "progress", **self._update(eid, done=done, failed=failed)})

        try:
            if workers <= 0:
                for task in tasks:
                    if cancel.is_set():
                        break
                    try:
                        res = _run_task(task[:3])
                    except Exception as e:
                        res = e
                    record(task, res)
            else:
                ctx = mp.get_context("spawn")
                with cf.ProcessPoolExecutor(max_workers=workers, mp_context=ctx) as pool:
                    futs = {pool.submit(_run_task, t[:3]): t for t in tasks}
                    for fut in cf.as_completed(futs):
                        if cancel.is_set():
                            for f in futs:
                                f.cancel()
                            break
                        try:
                            res = fut.result()
                        except Exception as e:
                            res = e
                        record(futs[fut], res)
            status = "cancelled" if cancel.is_set() else ("failed" if failed and not done else "finished")
            info = self._update(eid, status=status, finished_at=utcnow())
        except Exception as e:  # pragma: no cover
            info = self._update(eid, status="failed", error=repr(e), finished_at=utcnow())
        self._publish(eid, {"type": "finished", **info})
