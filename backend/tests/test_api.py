"""API integration tests (FastAPI TestClient, real app, temporary SQLite)."""

import json
import os
import tempfile
import time

import pytest
from fastapi.testclient import TestClient

from aegis.api.app import create_app
from aegis.config import Settings
from aegis.core import spec as S
from aegis.core.scenario import sample_scenario

SECRET = "test-jwt-secret-0123456789abcdef-xyz"   # >= 32 bytes, as Settings now requires
KEYS = ("admin:admin:k-admin,alice:researcher:k-alice,bob:researcher:k-bob,"
        "vera:verifier:k-vera")


@pytest.fixture(scope="module")
def client():
    tmp = tempfile.mkdtemp()
    url = "sqlite:///" + os.path.join(tmp, "api.db").replace("\\", "/")
    app = create_app(Settings(database_url=url, api_keys=KEYS, experiment_workers=0,
                              eval_key="e" * 32, jwt_secret=SECRET))
    with TestClient(app) as c:
        yield c


def tok(c, key):
    r = c.post("/api/v1/auth/token", json={"api_key": key})
    assert r.status_code == 200
    return {"Authorization": "Bearer " + r.json()["access_token"]}


@pytest.fixture(scope="module")
def H(client):
    return {k: tok(client, "k-" + k) for k in ("admin", "alice", "bob", "vera")}


def wait_finished(c, sid, h, timeout=90):
    t0 = time.time()
    while time.time() - t0 < timeout:
        s = c.get("/api/v1/simulations/%s" % sid, headers=h).json()
        if s["status"] in ("finished", "error"):
            return s
        time.sleep(0.2)
    raise AssertionError("simulation did not finish")


# ------------------------------------------------------------------ auth
def test_health_is_public_and_reports_backends(client):
    j = client.get("/api/v1/health").json()
    assert j["status"] == "ok" and j["database"] == "ok" and j["event_bus"] == "ok"


@pytest.mark.parametrize("path", ["/api/v1/agents", "/api/v1/simulations", "/api/v1/episodes",
                                  "/api/v1/system/info", "/api/v1/analytics/overview"])
def test_protected_endpoints_require_token(client, path):
    assert client.get(path).status_code == 401
    assert client.get(path, headers={"Authorization": "Bearer garbage"}).status_code == 401


def test_regression_custom_keys_honoured_and_dev_keys_rejected(client):
    """BUG (found by these tests): auth read process-global default settings,
    so configured keys/secret were ignored and dev keys stayed valid."""
    for dev in ("dev-admin-key", "dev-researcher-key", "dev-verifier-key"):
        assert client.post("/api/v1/auth/token", json={"api_key": dev}).status_code == 401
    assert client.post("/api/v1/auth/token", json={"api_key": "k-alice"}).json()["role"] == "researcher"


@pytest.mark.parametrize("field,value", [("jwt_secret", "short"), ("jwt_secret", "x" * 31),
                                         ("eval_key", "tooshort")])
def test_weak_secrets_refused_at_startup(field, value):
    """Hardening (found via PyJWT InsecureKeyLengthWarning in the container run):
    HS256 secrets < 32 bytes and hidden-eval keys < 16 bytes are rejected."""
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        Settings(**{field: value})
    assert Settings(eval_key="").eval_key is None  # Compose passes "" when unset


def test_bad_api_key_and_expired_token(client):
    assert client.post("/api/v1/auth/token", json={"api_key": "nope"}).status_code == 401
    import jwt
    expired = jwt.encode({"sub": "alice", "role": "researcher", "exp": 1}, SECRET, algorithm="HS256")
    assert client.get("/api/v1/agents", headers={"Authorization": "Bearer " + expired}).status_code == 401
    forged = jwt.encode({"sub": "x", "role": "admin", "exp": 4102444800}, "a-different-secret-of-sufficient-length", algorithm="HS256")
    assert client.get("/api/v1/agents", headers={"Authorization": "Bearer " + forged}).status_code == 401


def test_role_enforcement(client, H):
    body = {"agent": "heuristic", "family": "train", "seed": 1}
    assert client.post("/api/v1/simulations", json=body, headers=H["vera"]).status_code == 403
    assert client.put("/api/v1/system/config", json={"changes": {"max_sessions": 5}}, headers=H["alice"]).status_code == 403
    sid = client.post("/api/v1/simulations", json=body, headers=H["alice"]).json()["id"]
    assert client.post("/api/v1/verification/episodes/x", headers=H["alice"]).status_code == 403


# --------------------------------------------------- isolation & leakage
SECRET_KEYS = {"hidden", "line_attacks", "gen_attacks", "gen_cond0", "line_health0",
               "sensor_spoof", "sensor_stale", "forecast_bias_pm", "l_health", "g_cond"}


def walk_keys(x, out):
    if isinstance(x, dict):
        for k, v in x.items():
            out.add(k)
            walk_keys(v, out)
    elif isinstance(x, list):
        for v in x:
            walk_keys(v, out)
    return out


def test_no_hidden_state_in_any_simulation_payload(client, H):
    r = client.post("/api/v1/simulations", json={"agent": "external", "family": "adv:spoofed_tie_meter", "seed": 4},
                    headers=H["alice"])
    sid = r.json()["id"]
    payloads = [r.json(), client.get("/api/v1/simulations/%s" % sid, headers=H["alice"]).json(),
                client.get("/api/v1/simulations/%s/observation" % sid, headers=H["alice"]).json(),
                client.get("/api/v1/simulations/%s/frames" % sid, headers=H["alice"]).json()]
    for p in payloads:
        assert not (walk_keys(p, set()) & SECRET_KEYS)
    sc = sample_scenario(4, "adv:spoofed_tie_meter")
    secrets = {str(r_["key"]) for r_ in []} | {json.dumps(sc["hidden"]["sensor_spoof"])}
    blob = json.dumps(payloads)
    assert json.dumps(sc["hidden"]["line_attacks"]) not in blob


def test_cross_session_isolation(client, H):
    a = client.post("/api/v1/simulations", json={"agent": "heuristic", "family": "train", "seed": 2},
                    headers=H["alice"]).json()["id"]
    assert client.get("/api/v1/simulations/%s" % a, headers=H["bob"]).status_code == 404
    assert a not in [s["id"] for s in client.get("/api/v1/simulations", headers=H["bob"]).json()]
    assert client.get("/api/v1/simulations/%s" % a, headers=H["admin"]).status_code == 200


def test_concurrent_sessions_do_not_interfere(client, H):
    def make(seed, agent):
        return client.post("/api/v1/simulations", json={"agent": agent, "family": "train", "seed": seed},
                           headers=H["alice"]).json()["id"]
    a1, b1 = make(5, "greedy"), make(6, "random")
    for _ in range(20):  # interleave steps of two sessions
        client.post("/api/v1/simulations/%s/step" % a1, headers=H["alice"])
        client.post("/api/v1/simulations/%s/step" % b1, headers=H["alice"])
    a2 = make(5, "greedy")
    for _ in range(20):
        client.post("/api/v1/simulations/%s/step" % a2, headers=H["alice"])
    f1 = client.get("/api/v1/simulations/%s/frames" % a1, headers=H["alice"]).json()["frames"]
    f2 = client.get("/api/v1/simulations/%s/frames" % a2, headers=H["alice"]).json()["frames"]
    assert [f["cost_total"] for f in f1] == [f["cost_total"] for f in f2]


# ---------------------------------------------- external agents & validation
def test_agent_token_scope_and_server_side_validation(client, H):
    sid = client.post("/api/v1/simulations", json={"agent": "external", "family": "train", "seed": 8},
                      headers=H["alice"]).json()["id"]
    other = client.post("/api/v1/simulations", json={"agent": "external", "family": "train", "seed": 9},
                        headers=H["alice"]).json()["id"]
    at = client.post("/api/v1/simulations/%s/agent-token" % sid, headers=H["alice"]).json()["access_token"]
    A = {"Authorization": "Bearer " + at}
    assert client.get("/api/v1/simulations", headers=A).status_code == 403
    assert client.get("/api/v1/simulations/%s/observation" % other, headers=A).status_code == 403
    assert client.get("/api/v1/episodes", headers=A).status_code == 403
    obs = client.get("/api/v1/simulations/%s/observation" % sid, headers=A).json()["observation"]
    bad = {"dispatch": [10 ** 6] * S.N_GEN}
    r = client.post("/api/v1/simulations/%s/action" % sid, json={"action": bad}, headers=A)
    assert r.status_code == 422 and "E_DISPATCH_BOUNDS" in r.json()["errors"]
    assert client.get("/api/v1/simulations/%s/frames" % sid, headers=H["alice"]).json()["next"] == 1  # not stepped
    good = {"dispatch": [min(max(p, lo), hi) for p, lo, hi in zip(obs["gen_output"], obs["gen_lo"], obs["gen_hi"])]}
    r = client.post("/api/v1/simulations/%s/action" % sid, json={"action": good}, headers=A)
    assert r.status_code == 200 and r.json()["valid"] and r.json()["t"] == 1
    r = client.post("/api/v1/simulations/%s/action" % sid, json={"action": bad, "strict": False}, headers=A)
    assert r.status_code == 200 and r.json()["valid"] is False  # env semantics: hold + penalty


# ------------------------------------------- hidden seeds & verification
def test_hidden_seed_never_exposed(client, H):
    r = client.post("/api/v1/simulations", json={"agent": "greedy", "family": "test", "hidden_index": 2},
                    headers=H["alice"])
    assert r.status_code == 201
    s = r.json()
    assert s["seed"] is None and s["hidden_seed"] is True
    from aegis.core.scenario import hidden_seeds
    real = hidden_seeds("test", 3, b"e" * 32)[2]
    client.post("/api/v1/simulations/%s/start" % s["id"], json={"speed": 500}, headers=H["alice"])
    fin = wait_finished(client, s["id"], H["alice"])
    blob = json.dumps([fin, client.get("/api/v1/simulations/%s/frames" % s["id"], headers=H["alice"]).json()])
    assert str(real) not in blob
    ep = fin["episode_id"]
    exp = client.get("/api/v1/episodes/%s/export" % ep, headers=H["alice"]).json()
    assert exp["episode"]["seed"] is None and str(real) not in json.dumps(exp)
    # verifier can still verify server-side
    rep = client.post("/api/v1/verification/episodes/%s" % ep, headers=H["vera"]).json()
    assert rep["verdict"] == "accepted"
    sub = dict(exp["episode"])
    assert client.post("/api/v1/verification/submit", json={"submission": sub}, headers=H["vera"]).status_code == 422


def test_full_episode_verification_determinism_and_tamper(client, H):
    sid = client.post("/api/v1/simulations", json={"agent": "heuristic", "family": "adv:cascade_seed", "seed": 3},
                      headers=H["alice"]).json()["id"]
    client.post("/api/v1/simulations/%s/start" % sid, json={"speed": 500}, headers=H["alice"])
    fin = wait_finished(client, sid, H["alice"])
    assert fin["verification"]["verdict"] == "accepted"
    assert fin["verification"]["score"] == fin["verification"]["env_score"]
    ep = fin["episode_id"]
    rep = client.post("/api/v1/verification/episodes/%s" % ep, headers=H["vera"]).json()
    assert rep["verdict"] == "accepted" and len(rep["details"]["chains"]) == S.T
    det = client.post("/api/v1/verification/episodes/%s/determinism" % ep, headers=H["vera"]).json()
    assert det["verdict"] == "accepted" and all(v for k, v in det["details"]["checks"].items()
                                                 if k != "invariant_failures")
    exp = client.get("/api/v1/episodes/%s/export" % ep, headers=H["vera"]).json()["episode"]
    sub = {"env_version": exp["env_version"], "seed": exp["seed"], "family": exp["family"],
           "actions": list(exp["actions"]), "trace": exp["trace"], "claims": {"score": 1}}
    r = client.post("/api/v1/verification/submit", json={"submission": sub}, headers=H["vera"]).json()
    assert r["verdict"] == "accepted" and "claim_mismatch" in [i["code"] for i in r["issues"]]
    a = json.loads(sub["actions"][10])
    a["dispatch"][0] = 0 if a["dispatch"][0] else 1
    sub["actions"][10] = json.dumps(a, sort_keys=True, separators=(",", ":"))
    r = client.post("/api/v1/verification/submit", json={"submission": sub}, headers=H["vera"]).json()
    assert r["verdict"] == "rejected"


def test_frames_and_replay(client, H):
    eps = client.get("/api/v1/episodes", headers=H["alice"]).json()["items"]
    ep = eps[0]["id"]
    fr = client.get("/api/v1/episodes/%s/frames?start=0&end=5" % ep, headers=H["alice"]).json()
    assert fr["total"] >= 5 and len(fr["frames"]) == 5
    assert fr["frames"][1]["action"] is not None
    assert client.get("/api/v1/episodes/%s" % ep, headers=H["bob"]).status_code == 404


# -------------------------------------------------------------- websocket
def test_websocket_stream_and_resume(client, H):
    sid = client.post("/api/v1/simulations", json={"agent": "greedy", "family": "train", "seed": 12},
                      headers=H["alice"]).json()["id"]
    for _ in range(4):
        client.post("/api/v1/simulations/%s/step" % sid, headers=H["alice"])
    token = H["alice"]["Authorization"][7:]
    with client.websocket_connect("/api/v1/ws/simulations/%s?token=%s&since=2" % (sid, token)) as ws:
        hello = ws.receive_json()
        assert hello["type"] == "hello"
        ts = [ws.receive_json()["frame"]["t"] for _ in range(3)]
        assert ts == [2, 3, 4]
        client.post("/api/v1/simulations/%s/step" % sid, headers=H["alice"])
        nxt = ws.receive_json()
        assert nxt["type"] == "frame" and nxt["frame"]["t"] == 5
    with pytest.raises(Exception):
        with client.websocket_connect("/api/v1/ws/simulations/%s?token=bad" % sid) as ws:
            ws.receive_json()
    bob = H["bob"]["Authorization"][7:]
    with pytest.raises(Exception):
        with client.websocket_connect("/api/v1/ws/simulations/%s?token=%s" % (sid, bob)) as ws:
            ws.receive_json()


# ------------------------------------------- experiments, analytics, config
def test_experiment_runs_and_aggregates(client, H):
    r = client.post("/api/v1/experiments", json={"name": "t", "agents": ["greedy", "heuristic"],
                                                 "families": ["train"], "seeds": [21, 22]}, headers=H["alice"])
    assert r.status_code == 201
    eid = r.json()["id"]
    t0 = time.time()
    while time.time() - t0 < 120:
        e = client.get("/api/v1/experiments/%s" % eid, headers=H["alice"]).json()
        if e["status"] != "running":
            break
        time.sleep(0.3)
    assert e["status"] == "finished" and e["done"] == 4
    summ = {(x["agent"], x["family"]): x for x in e["summary"]}
    assert summ[("heuristic", "train")]["n"] == 2 and summ[("heuristic", "train")]["rejected"] == 0
    lb = client.get("/api/v1/analytics/leaderboard", headers=H["alice"]).json()
    assert {x["agent"] for x in lb} >= {"greedy", "heuristic"}
    pr = client.get("/api/v1/analytics/paired?a=heuristic&b=greedy&experiment_id=%s" % eid, headers=H["alice"]).json()
    assert pr["n"] == 2
    bad = client.post("/api/v1/experiments", json={"agents": ["nope"], "families": ["train"], "seeds": [1]},
                      headers=H["alice"])
    assert bad.status_code == 422


def test_runtime_config_validation(client, H):
    r = client.put("/api/v1/system/config", json={"changes": {"max_sessions": 0}}, headers=H["admin"])
    assert r.status_code == 422
    r = client.put("/api/v1/system/config", json={"changes": {"default_speed": 12.5}}, headers=H["admin"])
    assert r.status_code == 200
    vals = {x["key"]: x["value"] for x in r.json()["settings"]}
    assert vals["default_speed"] == 12.5
    info = client.get("/api/v1/system/info", headers=H["admin"]).json()
    assert info["hidden_eval_enabled"] is True and "eval_key" not in json.dumps(info)


def test_regression_timestamps_carry_utc_offset(client, H):
    """BUG (found in browser verification): SQLite returns naive datetimes, so
    timestamps were serialized without an offset and browsers parsed them as
    local time ('6h ago' for a run started minutes earlier in UTC+5:30)."""
    import datetime as dt
    eid = client.post("/api/v1/experiments", json={"name": "ts", "agents": ["greedy"], "families": ["train"],
                                                    "seeds": [31]}, headers=H["admin"]).json()["id"]
    t0 = time.time()
    while client.get("/api/v1/experiments/%s" % eid, headers=H["admin"]).json()["status"] == "running":
        assert time.time() - t0 < 60
        time.sleep(0.2)
    exps = client.get("/api/v1/experiments", headers=H["admin"]).json()
    eps = client.get("/api/v1/episodes", headers=H["admin"]).json()["items"]
    stamps = [x["created_at"] for x in exps + eps]
    assert stamps
    for s in stamps:
        parsed = dt.datetime.fromisoformat(s)
        assert parsed.tzinfo is not None
        assert abs((dt.datetime.now(dt.timezone.utc) - parsed).total_seconds()) < 3600
