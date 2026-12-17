"""Step 19: Core calls the connector runner over HTTP (test-connection). Only 127.0.0.1 fakes; nothing else is contacted.

Covers ok / failed probe, runner down, timeout, wrong secret (401), busy (503), 422 mapping, fail-closed permission,
secrecy (token and service secret never in a response or a log), and that Core imports no ``connectors`` code.
"""
from __future__ import annotations

import ast
import dataclasses
import json
import logging
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # tests/ (for fakes)
from app.api import connector_setup_api as api  # noqa: E402
from app.boxes.config.api import config_box
from app.boxes.identity.impl.rbac import Authorization, Scope
from app.boxes.ingestion.api import IngestionError  # noqa: E402
from fakes.identity import FakeIdentity  # noqa: E402
from fakes.ingestion import FakeIngest  # noqa: E402

ROOT = Path(__file__).parents[2]
SECRET = "runner-secret-0123456789"
TOKEN = "vendor-token-SUPERSECRET-42"
ORIGIN = "https://vendor.example"
ROUTE = "/api/v1/connectors/test-connection"
BODY = {"connector_id": "anzma.reference-rest", "endpoint_url": ORIGIN, "bearer_token": TOKEN,
        "building_code": "B1", "system_code": "ACCESS_CONTROL"}


class _Runner(BaseHTTPRequestHandler):
    mode = "ok"
    seen: list = []

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        type(self).seen.append((self.path, self.headers.get(api.SECRET_HEADER), json.loads(body)))
        if self.headers.get(api.SECRET_HEADER) != SECRET:
            return self._send(401, {"detail": {"code": "RUNNER_AUTH_INVALID", "message": "Service credential missing or invalid."}})
        mode = type(self).mode
        if mode == "busy":
            return self._send(503, {"detail": {"code": "RUNNER_BUSY", "message": "busy"}})
        if mode == "422":
            return self._send(422, {"detail": {"code": "ENDPOINT_NOT_APPROVED", "message": "runner text " + TOKEN}})
        if mode == "500":
            return self._send(500, {"detail": {"code": "RUNNER_ERROR", "message": "boom " + TOKEN}})
        if mode == "garbage":
            return self._send(200, {"ok": "yes"})
        if mode == "hang":
            threading.Event().wait(3)
        ok = mode != "fail"
        self._send(200, {"connector_id": "anzma.reference-rest", "ok": ok, "checked_at": "x", "latency_ms": 1,
                         "capabilities": ["history.events", "history.read", "evil " + TOKEN], "error_code": None if ok else "CONNECTION_FAILED",
                         "message": "vendor says " + TOKEN})

    def _send(self, status, value):
        data = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


@pytest.fixture()
def runner():
    _Runner.mode, _Runner.seen = "ok", []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Runner)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def _free_url() -> str:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{s.getsockname()[1]}"  # closed again: nothing listens


class _Identity(FakeIdentity):
    def building_id(self, code):
        if code == "DOWN":
            raise RuntimeError("db down " + TOKEN)
        return {"B1": 5, "B2": 6}.get(code)


class _Manifests(FakeIngest):
    """The manifest table, as the runtime registered it (the packaged manifest's capabilities); Core reads no file."""

    def get_manifest(self, adapter_id, version=None):
        from connectors.reference_rest.connector import ReferenceRESTConnector
        return {"id": adapter_id, "capabilities": list(ReferenceRESTConnector.manifest.capabilities)}


def _client(monkeypatch, url, secret=SECRET, principal="none", authz=None, timeout=None, origin=ORIGIN, ingest=None):
    monkeypatch.setenv("ANZMA_RUNNER_URL", url)
    monkeypatch.setenv("ANZMA_RUNNER_SECRET", secret)
    monkeypatch.setenv("ANZMA_CONNECTOR_ALLOWED_ORIGINS", origin)
    monkeypatch.setenv("ANZMA_CONNECTOR_ALLOW_HTTP_ORIGINS", origin)
    if timeout is not None:
        real = config_box()

        class Short:
            def connectors(self):
                return dataclasses.replace(real.connectors(), runner_timeout_seconds=timeout)

        monkeypatch.setattr(api, "config_box", lambda: Short())
    app = FastAPI()

    @app.middleware("http")
    async def fake_identity(request, call_next):
        if principal != "none":
            request.state.principal = principal
            request.state.authorization = authz
        return await call_next(request)

    app.include_router(api.create_router(_Identity(), ingest if ingest is not None else _Manifests()))
    return TestClient(app)


class _User:
    kind = "user"


def _authz(*scopes, permissions=("connectors.test",)):
    return Authorization(user_id=1, email="a@b", permissions=frozenset(permissions), scopes=tuple(scopes))


def _detail(response):
    return response.json()["detail"]


def test_ok_and_failed_probe_are_relayed_with_fixed_text(monkeypatch, runner):
    client = _client(monkeypatch, runner)
    got = client.post(ROUTE, json=BODY)
    assert got.status_code == 200
    data = got.json()
    assert set(data) == {"connector_id", "ok", "checked_at", "latency_ms", "capabilities", "error_code", "message"}
    assert data["ok"] is True and data["capabilities"] == ["history.events"] and data["error_code"] is None
    path, secret, sent = _Runner.seen[-1]
    assert (path, secret) == ("/v1/test-connection", SECRET)
    assert sent == {"connector_id": "anzma.reference-rest", "endpoint_url": ORIGIN, "bearer_token": TOKEN}
    _Runner.mode = "fail"
    data = client.post(ROUTE, json=BODY).json()
    assert data["ok"] is False and data["error_code"] == "CONNECTION_FAILED" and TOKEN not in json.dumps(data)


def test_runner_down(monkeypatch):
    got = _client(monkeypatch, _free_url()).post(ROUTE, json=BODY)
    assert got.status_code == 503 and _detail(got) == {"code": "RUNNER_UNAVAILABLE",
                                                       "message": "The connector service is not reachable."}
    assert "127.0.0.1" not in got.text and TOKEN not in got.text and SECRET not in got.text


def test_runner_not_configured(monkeypatch):
    got = _client(monkeypatch, "", secret="").post(ROUTE, json=BODY)
    assert got.status_code == 503 and _detail(got)["code"] == "RUNNER_UNAVAILABLE"


def test_runner_timeout(monkeypatch, runner):
    _Runner.mode = "hang"
    got = _client(monkeypatch, runner, timeout=1).post(ROUTE, json=BODY)
    assert got.status_code == 503 and _detail(got)["code"] == "RUNNER_UNAVAILABLE"


def test_wrong_secret_is_unavailable_not_a_credential_error(monkeypatch, runner):
    got = _client(monkeypatch, runner, secret="another-secret-9876543210").post(ROUTE, json=BODY)
    assert got.status_code == 503 and _detail(got)["code"] == "RUNNER_UNAVAILABLE"
    assert "another-secret" not in got.text


def test_runner_busy(monkeypatch, runner):
    _Runner.mode = "busy"
    got = _client(monkeypatch, runner).post(ROUTE, json=BODY)
    assert got.status_code == 503 and _detail(got)["code"] == "RUNNER_BUSY"


def test_runner_422_maps_to_the_core_error_shape(monkeypatch, runner):
    _Runner.mode = "422"
    got = _client(monkeypatch, runner).post(ROUTE, json=BODY)
    assert got.status_code == 422
    assert _detail(got) == {"code": "ENDPOINT_NOT_APPROVED", "message": "This endpoint is not approved by the system operator."}


@pytest.mark.parametrize("mode", ["500", "garbage"])
def test_other_runner_answers_are_unavailable_and_sanitized(monkeypatch, runner, mode):
    _Runner.mode = mode
    got = _client(monkeypatch, runner).post(ROUTE, json=BODY)
    assert got.status_code == 503 and _detail(got)["code"] == "RUNNER_UNAVAILABLE" and TOKEN not in got.text


def test_core_prechecks_stay_before_the_runner(monkeypatch, runner):
    client = _client(monkeypatch, runner)
    assert client.post(ROUTE, json={**BODY, "endpoint_url": "https://other.example"}).status_code == 422
    assert client.post(ROUTE, json={**BODY, "extra": 1}).status_code == 422
    assert client.post(ROUTE, content=b"x" * 9000).status_code == 413
    assert _Runner.seen == []


def test_token_and_secret_never_in_logs_or_responses(monkeypatch, runner, caplog):
    caplog.set_level(logging.DEBUG)
    cases = [(m, runner, SECRET) for m in ("ok", "fail", "busy", "422", "500", "hang")]
    cases += [("ok", runner, "bad-secret-0123456789"), ("ok", _free_url(), SECRET)]
    for mode, url, secret in cases:
        _Runner.mode = mode
        got = _client(monkeypatch, url, secret=secret, timeout=1 if mode == "hang" else None).post(ROUTE, json=BODY)
        for hidden in (TOKEN, SECRET, "bad-secret-0123456789"):
            assert hidden not in got.text and hidden not in str(got.headers)
    assert caplog.records
    for hidden in (TOKEN, SECRET, "bad-secret-0123456789"):
        assert hidden not in caplog.text


def test_settings_hide_the_secret_and_default_safely():
    s = config_box().connectors({})
    assert (s.runner_url, s.runner_secret, s.runner_timeout_seconds) == ("", "", 15)
    s = config_box().connectors({"ANZMA_RUNNER_URL": "https://runner:18112/", "ANZMA_RUNNER_SECRET": SECRET,
                                 "ANZMA_RUNNER_TIMEOUT_SECONDS": "5"})
    assert s.runner_url == "https://runner:18112" and s.runner_timeout_seconds == 15   # below the runner deadline: default
    assert SECRET not in repr(s) and SECRET not in str(s)


@pytest.mark.parametrize("scopes,permissions,allowed", [
    ([Scope(None, None)], ("connectors.test",), True),
    ([Scope(None, "ACCESS_CONTROL")], ("connectors.test",), True),
    ([Scope(None, "CCTV")], ("connectors.test",), False),
    ([Scope(5, None)], ("connectors.test",), True),           # B1 is building 5
    ([Scope(6, None)], ("connectors.test",), False),
    ([Scope(5, "CCTV")], ("connectors.test",), False),
    ([], ("connectors.test",), False),
    ([Scope(None, None)], ("alerts.view",), False),
])
def test_permission_fails_closed(monkeypatch, runner, scopes, permissions, allowed):
    client = _client(monkeypatch, runner, principal=_User(), authz=_authz(*scopes, permissions=permissions))
    got = client.post(ROUTE, json=BODY)
    assert (got.status_code == 200) is allowed
    assert allowed or (got.status_code == 403 and _detail(got)["code"] == "CONNECTOR_SCOPE_DENIED")
    assert bool(_Runner.seen) is allowed


def test_signed_in_user_without_scope_fields_or_authorization_is_denied(monkeypatch, runner):
    assert _client(monkeypatch, runner, principal=_User(), authz=None).post(ROUTE, json=BODY).status_code == 403
    client = _client(monkeypatch, runner, principal=_User(), authz=_authz(Scope(None, None)))
    assert client.post(ROUTE, json={k: v for k, v in BODY.items() if k != "building_code"}).status_code == 403
    assert _Runner.seen == []


def test_unknown_building_and_system_and_db_failure(monkeypatch, runner):
    unrestricted = _client(monkeypatch, runner, principal=_User(), authz=_authz(Scope(None, None)))
    got = unrestricted.post(ROUTE, json={**BODY, "building_code": "NOPE"})
    assert got.status_code == 422 and _detail(got)["code"] == "BUILDING_UNKNOWN"
    assert unrestricted.post(ROUTE, json={**BODY, "system_code": "TOASTER"}).status_code == 422
    one_building = _client(monkeypatch, runner, principal=_User(), authz=_authz(Scope(5, None)))
    assert one_building.post(ROUTE, json={**BODY, "building_code": "NOPE"}).status_code == 403   # no existence oracle
    got = unrestricted.post(ROUTE, json={**BODY, "building_code": "DOWN"})
    assert got.status_code == 503 and _detail(got)["code"] == "AUTHZ_UNAVAILABLE" and TOKEN not in got.text
    assert _Runner.seen == []


def test_an_empty_manifest_table_is_a_typed_503_and_the_runner_is_not_called(monkeypatch, runner):
    empty = FakeIngest(fail_with=IngestionError(404, "MANIFEST_NOT_REGISTERED", "none"))
    got = _client(monkeypatch, runner, ingest=empty).post(ROUTE, json=BODY)
    assert got.status_code == 503 and _detail(got)["code"] == "CONNECTOR_MANIFEST_NOT_REGISTERED" and _Runner.seen == []
    broken = FakeIngest(fail_with=IngestionError(503, "SERVICE_UNAVAILABLE", "db"))
    got = _client(monkeypatch, runner, ingest=broken).post(ROUTE, json=BODY)
    assert got.status_code == 503 and _detail(got)["code"] == "CONNECTOR_MANIFEST_UNAVAILABLE" and _Runner.seen == []


def test_capabilities_come_from_the_registered_manifest_not_from_a_file(monkeypatch, runner):
    class Registered(FakeIngest):
        def get_manifest(self, adapter_id, version=None):
            return {"id": adapter_id, "capabilities": ["history.read"]}   # differs from the packaged file on purpose

    got = _client(monkeypatch, runner, ingest=Registered()).post(ROUTE, json=BODY)
    assert got.status_code == 200 and got.json()["capabilities"] == ["history.read"]


def test_the_setup_path_never_reads_a_manifest_file(monkeypatch, runner):
    import builtins
    import importlib.util
    import pathlib

    def refuse(*args, **kwargs):
        raise AssertionError("the setup path touched the filesystem")

    path = ROOT / "app" / "api" / "connector_setup_api.py"
    source = path.read_text(encoding="utf-8")
    real_open = builtins.open
    # A fresh import of the module must not read any manifest, and a whole request must not either.
    monkeypatch.setattr(pathlib.Path, "read_text", refuse)
    monkeypatch.setattr(builtins, "open", lambda f, *a, **k: refuse() if "manifest" in str(f) else real_open(f, *a, **k))
    spec = importlib.util.spec_from_file_location("setup_api_fresh", path)
    spec.loader.exec_module(importlib.util.module_from_spec(spec))
    assert api.CONNECTOR_ID == "anzma.reference-rest" and not hasattr(api, "_PACKAGED_MANIFEST")
    assert _client(monkeypatch, runner).post(ROUTE, json=BODY).status_code == 200
    assert "manifest.json" not in source and "read_text" not in source


@pytest.mark.parametrize("url,usable", [
    ("https://runner.internal:18112", True), ("https://runner.internal:18112/", True),
    ("http://127.0.0.1:18112", True), ("http://localhost:18112", True),
    ("http://runner:18112", False), ("ftp://runner", False), ("https://", False),
    ("https://u:p@runner", False), ("https://runner/x", False), ("https://runner?a=1", False),
    ("https://runner#f", False), ("https://runner:99999", False), ("runner:18112", False),
])
def test_runner_url_is_validated_at_load(url, usable, caplog):
    caplog.set_level(logging.WARNING)
    got = config_box().connectors({"ANZMA_RUNNER_URL": url}).runner_url
    assert (got != "") is usable
    assert url not in caplog.text or usable   # the rejected value is never logged


def test_plain_http_runner_host_is_an_explicit_opt_in():
    env = {"ANZMA_RUNNER_URL": "http://runner:18112", "ANZMA_RUNNER_ALLOW_HTTP_HOSTS": "other, Runner"}
    assert config_box().connectors(env).runner_url == "http://runner:18112"


@pytest.mark.parametrize("secret", ["short", "x" * 15, "caf\u00e9-secret-0123456789"])
def test_short_or_non_ascii_secret_means_not_configured(secret):
    assert config_box().connectors({"ANZMA_RUNNER_SECRET": secret}).runner_secret == ""


def test_core_imports_no_connectors_code():
    """R3-12: Core talks to the runner by HTTP (connector_management_api was deleted 2026-12-16, O3)."""
    found = set()
    for path in (ROOT / "app").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = ([a.name for a in node.names] if isinstance(node, ast.Import)
                     else [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
            if any(n == "connectors" or n.startswith("connectors.") for n in names):
                found.add(path.relative_to(ROOT).as_posix())
    assert found == set()


# ---- end to end: Core handler -> the REAL `python -m connectors.runner` subprocess -> a fake vendor (all 127.0.0.1)
class _Vendor(BaseHTTPRequestHandler):
    def do_GET(self):
        ok = self.headers.get("Authorization") == "Bearer " + TOKEN
        data = json.dumps({"items": [], "next_cursor": None, "complete": True} if ok else {"error": "no"}).encode()
        self.send_response(200 if ok else 401)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture()
def real_runner():
    vendor = ThreadingHTTPServer(("127.0.0.1", 0), _Vendor)
    threading.Thread(target=vendor.serve_forever, daemon=True).start()
    origin = f"http://127.0.0.1:{vendor.server_address[1]}"
    port = _free_port()
    env = {**os.environ, "ANZMA_RUNNER_SECRET": SECRET, "ANZMA_RUNNER_BIND": "127.0.0.1", "ANZMA_RUNNER_PORT": str(port),
           "ANZMA_CONNECTOR_ALLOWED_ORIGINS": origin, "ANZMA_CONNECTOR_ALLOW_HTTP_ORIGINS": origin,
           "ANZMA_RUNNER_ALLOW_PRIVATE_HOSTS": "127.0.0.1"}
    proc = subprocess.Popen([sys.executable, "-m", "connectors.runner"], cwd=ROOT, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(100):
            try:
                urllib.request.urlopen(url + "/health", timeout=1).read()
                break
            except OSError:
                assert proc.poll() is None, "runner exited early"
                time.sleep(0.1)
        else:
            pytest.fail("runner did not start")
        yield url, origin, proc
    finally:
        proc.terminate()
        output = proc.communicate(timeout=10)[0].decode(errors="replace")
        vendor.shutdown()
        vendor.server_close()
        assert TOKEN not in output and SECRET not in output   # the runner's own log is clean too


def test_end_to_end_real_runner(monkeypatch, real_runner):
    url, origin, proc = real_runner
    body = {**BODY, "endpoint_url": origin}
    good = _client(monkeypatch, url, origin=origin).post(ROUTE, json=body)
    assert good.status_code == 200 and good.json()["ok"] is True and good.json()["capabilities"] == ["history.events"]
    wrong_token = _client(monkeypatch, url, origin=origin).post(ROUTE, json={**body, "bearer_token": "not-the-token-0000"})
    assert wrong_token.status_code == 200 and wrong_token.json()["ok"] is False
    bad = _client(monkeypatch, url, secret="another-secret-9876543210", origin=origin).post(ROUTE, json=body)
    assert bad.status_code == 503 and _detail(bad)["code"] == "RUNNER_UNAVAILABLE"
    proc.terminate()
    proc.wait(timeout=10)
    down = _client(monkeypatch, url, origin=origin).post(ROUTE, json=body)
    assert down.status_code == 503 and _detail(down)["code"] == "RUNNER_UNAVAILABLE"
    for got in (good, wrong_token, bad, down):
        assert TOKEN not in got.text and SECRET not in got.text


def test_runner_and_core_agree_on_the_connector_id_declared_by_the_manifest():
    from app.api import connector_setup_api as api
    from connectors.runner import service
    from connectors.reference_rest.connector import ReferenceRESTConnector
    assert service.CONNECTOR_ID == api.CONNECTOR_ID == ReferenceRESTConnector.manifest.id == "anzma.reference-rest"
