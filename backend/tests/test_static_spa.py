"""Single-container mode: the API process also serves the built frontend."""

import os
import tempfile

import pytest
from fastapi.testclient import TestClient

from aegis.api.app import create_app
from aegis.config import Settings


@pytest.fixture(scope="module")
def client():
    tmp = tempfile.mkdtemp()
    web = os.path.join(tmp, "web")
    os.makedirs(os.path.join(web, "assets"))
    with open(os.path.join(web, "index.html"), "w") as fh:
        fh.write('<!doctype html><div id="root"></div>')
    with open(os.path.join(web, "assets", "app-123.js"), "w") as fh:
        fh.write("console.log('aegis')")
    with open(os.path.join(tmp, "secret.txt"), "w") as fh:
        fh.write("must-not-be-served")
    url = "sqlite:///" + os.path.join(tmp, "s.db").replace("\\", "/")
    app = create_app(Settings(database_url=url, static_dir=web, experiment_workers=0))
    with TestClient(app) as c:
        yield c


def test_index_and_client_side_routes(client):
    for path in ("/", "/replay?episode=abc", "/verification", "/some/deep/route"):
        r = client.get(path)
        assert r.status_code == 200 and '<div id="root">' in r.text, path


def test_hashed_assets_served(client):
    r = client.get("/assets/app-123.js")
    assert r.status_code == 200 and "aegis" in r.text


def test_api_routes_not_shadowed(client):
    assert client.get("/api/v1/health").json()["status"] == "ok"
    assert client.get("/api/v1/agents").status_code == 401        # auth still enforced
    r = client.get("/api/v1/does-not-exist")
    assert r.status_code == 404 and "root" not in r.text           # JSON 404, not the SPA
    assert client.get("/openapi.json").status_code == 200


def test_path_traversal_never_escapes_build_dir(client):
    for path in ("/../secret.txt", "/%2e%2e/secret.txt", "/assets/../../secret.txt", "/..%2fsecret.txt"):
        r = client.get(path)
        assert "must-not-be-served" not in r.text, path


def test_missing_index_fails_fast():
    with pytest.raises(RuntimeError):
        create_app(Settings(database_url="sqlite://", static_dir=tempfile.mkdtemp()))
