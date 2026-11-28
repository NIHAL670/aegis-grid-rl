"""End-to-end smoke test of the Docker Compose stack, through the nginx front door.

    python scripts/compose_smoke.py [--base http://localhost:8080] [--phase main|persist]
    python scripts/compose_smoke.py --base https://<space>.hf.space --env-file .env.space            --expect-db sqlite --expect-bus memory          # verify a Hugging Face deployment

phase "main":    backends, auth/roles, simulation -> oracle verification,
                 WebSocket stream + resume through nginx, hidden seeds,
                 experiments in container worker processes, tamper rejection.
phase "persist": run after `docker compose restart backend`; checks that the
                 episodes/experiments written in "main" survived in PostgreSQL.
Exits non-zero on the first failed check.
"""

import argparse
import asyncio
import json
import sys
import time

import httpx
import websockets

STATE_FILE = "compose-smoke-state.json"
results = []
KEYS = {"admin": "dev-admin-key", "researcher": "dev-researcher-key", "verifier": "dev-verifier-key"}
EXPECT = {"db": "postgresql", "bus": "redis"}


def load_keys(env_file):
    """Read role keys from an env file holding AEGIS_API_KEYS=name:role:key,..."""
    with open(env_file, encoding="utf-8") as fh:
        for line in fh:
            if line.startswith("AEGIS_API_KEYS="):
                for item in line.split("=", 1)[1].strip().split(","):
                    _, role, key = item.split(":", 2)
                    KEYS[role] = key


def check(name, cond, detail=""):
    results.append((name, bool(cond)))
    print(("PASS " if cond else "FAIL ") + name + (("  -- " + str(detail)) if detail and not cond else ""))
    if not cond:
        sys.exit(1)


def login(c, key):
    r = c.post("/api/v1/auth/token", json={"api_key": key})
    r.raise_for_status()
    return {"Authorization": "Bearer " + r.json()["access_token"]}, r.json()["access_token"]


def wait(c, url, h, done, timeout=300):
    t0 = time.time()
    while time.time() - t0 < timeout:
        j = c.get(url, headers=h).json()
        if done(j):
            return j
        time.sleep(0.5)
    raise TimeoutError(url)


async def ws_frames(base, sid, token, since, n):
    url = base.replace("http", "ws", 1) + "/api/v1/ws/simulations/%s?token=%s&since=%d" % (sid, token, since)
    out = []
    async with websockets.connect(url) as ws:
        hello = json.loads(await ws.recv())
        assert hello["type"] == "hello"
        while len(out) < n:
            msg = json.loads(await asyncio.wait_for(ws.recv(), 20))
            if msg["type"] == "frame":
                out.append(msg["frame"]["t"])
    return out


async def ws_rejects(base, sid, token):
    url = base.replace("http", "ws", 1) + "/api/v1/ws/simulations/%s?token=%s" % (sid, token)
    try:
        async with websockets.connect(url) as ws:
            await asyncio.wait_for(ws.recv(), 5)
        return False
    except Exception:
        return True


def main_phase(base):
    c = httpx.Client(base_url=base, timeout=60)
    h = c.get("/api/v1/health").json()
    check("health ok via front door", h["status"] == "ok", h)
    H, tok = login(c, KEYS["admin"])
    R, rtok = login(c, KEYS["researcher"])
    V, _ = login(c, KEYS["verifier"])
    info = c.get("/api/v1/system/info", headers=H).json()
    check("database backend is %s" % EXPECT["db"], info["database_backend"] == EXPECT["db"], info["database_backend"])
    check("event bus backend is %s" % EXPECT["bus"], info["event_bus_backend"] == EXPECT["bus"], info["event_bus_backend"])
    check("hidden evaluation enabled", info["hidden_eval_enabled"] is True)
    check("SPA served", "<div id=\"root\">" in c.get("/").text)
    check("SPA deep link falls back to index.html", "<div id=\"root\">" in c.get("/replay?episode=x").text)
    check("OpenAPI docs proxied", c.get("/openapi.json").status_code == 200)
    check("unauthenticated request rejected", c.get("/api/v1/agents").status_code == 401)
    check("verifier cannot create simulations",
          c.post("/api/v1/simulations", json={"agent": "greedy", "seed": 1}, headers=V).status_code == 403)

    # full simulation -> oracle verification, streamed over WebSocket via nginx
    sim = c.post("/api/v1/simulations", json={"agent": "heuristic", "family": "adv:cascade_seed", "seed": 3},
                 headers=R).json()
    sid = sim["id"]
    for _ in range(5):
        c.post("/api/v1/simulations/%s/step" % sid, headers=R)
    ts = asyncio.run(ws_frames(base, sid, rtok, 2, 4))
    check("websocket backlog + resume (since=2)", ts == [2, 3, 4, 5], ts)
    check("websocket rejects invalid token", asyncio.run(ws_rejects(base, sid, "bad")))
    c.post("/api/v1/simulations/%s/start" % sid, json={"speed": 60}, headers=R)
    live = asyncio.run(ws_frames(base, sid, rtok, 6, 10))
    check("websocket live frames strictly increasing", live == sorted(set(live)) and live[0] == 6, live)
    fin = wait(c, "/api/v1/simulations/%s" % sid, R, lambda j: j["status"] in ("finished", "error"))
    v = fin["verification"] or {}
    check("simulation finished and oracle-verified", fin["status"] == "finished" and v.get("verdict") == "accepted", fin)
    check("oracle score equals env score", v.get("score") == v.get("env_score"), v)
    ep = fin["episode_id"]

    rep = c.post("/api/v1/verification/episodes/%s" % ep, headers=V).json()
    check("verifier re-verification accepted", rep["verdict"] == "accepted", rep["issues"])
    det = c.post("/api/v1/verification/episodes/%s/determinism" % ep, headers=V).json()
    check("determinism check accepted (Linux container)", det["verdict"] == "accepted", det.get("details", {}).get("checks"))
    exp = c.get("/api/v1/episodes/%s/export" % ep, headers=V).json()["episode"]
    sub = {k: exp[k] for k in ("env_version", "seed", "family", "actions", "trace")}
    a = json.loads(sub["actions"][20])
    a["dispatch"][0] = a["dispatch"][0] + (1 if a["dispatch"][0] == 0 else -1)
    sub["actions"][20] = json.dumps(a, sort_keys=True, separators=(",", ":"))
    t = c.post("/api/v1/verification/submit", json={"submission": sub}, headers=V).json()
    check("tampered submission rejected at step 20",
          t["verdict"] == "rejected" and any(i["code"] == "trace_mismatch" and i["detail"]["step"] == 20
                                             for i in t["issues"]), t["issues"])

    # hidden seed
    hs = c.post("/api/v1/simulations", json={"agent": "greedy", "family": "test", "hidden_index": 4}, headers=R).json()
    check("hidden-seed simulation hides its seed", hs["seed"] is None and hs["hidden_seed"] is True)
    c.post("/api/v1/simulations/%s/start" % hs["id"], json={"speed": 200}, headers=R)
    hfin = wait(c, "/api/v1/simulations/%s" % hs["id"], R, lambda j: j["status"] in ("finished", "error"))
    check("hidden-seed episode verified server-side", (hfin["verification"] or {}).get("verdict") == "accepted", hfin)

    # experiment in container worker processes (spawn)
    e = c.post("/api/v1/experiments", json={"name": "compose smoke", "agents": ["greedy", "heuristic", "model_based"],
                                            "families": ["train"], "seeds": [500, 501]}, headers=R).json()
    ef = wait(c, "/api/v1/experiments/%s" % e["id"], R, lambda j: j["status"] != "running", timeout=600)
    check("experiment finished in worker processes", ef["status"] == "finished" and ef["done"] == 6 and ef["failed"] == 0, ef)
    check("experiment summary aggregated", len(ef["summary"]) == 3 and all(x["rejected"] == 0 for x in ef["summary"]))
    lb = c.get("/api/v1/analytics/leaderboard", headers=R).json()
    check("leaderboard populated", {"greedy", "heuristic", "model_based"} <= {x["agent"] for x in lb})

    n_eps = c.get("/api/v1/episodes", headers=H).json()["total"]
    with open(STATE_FILE, "w") as fh:
        json.dump({"episode": ep, "experiment": e["id"], "episodes": n_eps}, fh)
    print("\n%d checks passed" % len(results))


def persist_phase(base):
    c = httpx.Client(base_url=base, timeout=60)
    with open(STATE_FILE) as fh:
        st = json.load(fh)
    wait(c, "/api/v1/health", {}, lambda j: j.get("status") == "ok", timeout=120)
    H, _ = login(c, KEYS["admin"])
    check("episode count survived backend restart",
          c.get("/api/v1/episodes", headers=H).json()["total"] == st["episodes"])
    check("episode retrievable after restart", c.get("/api/v1/episodes/%s" % st["episode"], headers=H).status_code == 200)
    exp = c.get("/api/v1/experiments/%s" % st["experiment"], headers=H).json()
    check("experiment survived restart", exp["status"] == "finished" and exp["done"] == 6)
    V, _ = login(c, KEYS["verifier"])
    rep = c.post("/api/v1/verification/episodes/%s" % st["episode"], headers=V).json()
    check("stored episode re-verifies after restart", rep["verdict"] == "accepted")
    print("\n%d checks passed" % len(results))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:8080")
    ap.add_argument("--phase", default="main", choices=["main", "persist"])
    ap.add_argument("--env-file", help="file with AEGIS_API_KEYS=... (e.g. .env.space)")
    ap.add_argument("--expect-db", default="postgresql")
    ap.add_argument("--expect-bus", default="redis")
    a = ap.parse_args()
    if a.env_file:
        load_keys(a.env_file)
    EXPECT.update(db=a.expect_db, bus=a.expect_bus)
    if a.phase == "main" and a.env_file:
        c0 = httpx.Client(base_url=a.base, timeout=60)
        r0 = c0.post("/api/v1/auth/token", json={"api_key": "dev-admin-key"})
        check("development keys are rejected in this deployment", r0.status_code == 401, r0.status_code)
    (main_phase if a.phase == "main" else persist_phase)(a.base)
