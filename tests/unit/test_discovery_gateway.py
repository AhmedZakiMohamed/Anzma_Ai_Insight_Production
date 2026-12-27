"""HttpConnectorGateway (step 2b.9): fake transport only, no network. Status table, bounds, token handling."""
import json
import logging
import ssl

import httpx
import pytest

from app.boxes.config.api import DiscoverySettings
from app.boxes.discovery import api as discovery_api
from app.boxes.discovery.errors import GatewayError
from app.boxes.discovery.impl import gateway as gw

TOKEN = "T0ken-canary-" + "x" * 24
SNAP = {"contract_version": "inventory/1.2", "assets": []}


@pytest.fixture
def token_file(tmp_path):
    p = tmp_path / "discovery_token"
    p.write_text(TOKEN + "\n")
    return p


def make(token_file, handler, url="http://127.0.0.1:18113", timeout=700):
    s = DiscoverySettings(url, str(token_file), (), timeout)
    return gw.HttpConnectorGateway(s, transport=httpx.MockTransport(handler))


def ok_reply(body=None, **headers):
    raw = json.dumps(body if body is not None else {"snapshot": SNAP}).encode()
    return httpx.Response(200, content=raw, headers={"Content-Type": "application/json", **headers})


def err(status, code=None, **headers):
    body = {"detail": {"code": code, "message": "vendor text canary"}} if code else {}
    return httpx.Response(status, json=body, headers=headers)


def fail_of(g, instance="ref-a"):
    with pytest.raises(GatewayError) as e:
        g.discover(instance)
    return e.value


def test_happy_path_posts_to_the_one_route_with_the_bearer_from_the_file(token_file):
    seen = []
    g = make(token_file, lambda r: seen.append(r) or ok_reply())
    assert g.discover("ref-a") == SNAP
    r = seen[0]
    assert (r.method, str(r.url)) == ("POST", "http://127.0.0.1:18113/v1/instances/ref-a/discover")
    assert r.headers["authorization"] == f"Bearer {TOKEN}"


def test_the_token_file_is_re_read_at_every_call(token_file):
    seen = []
    g = make(token_file, lambda r: seen.append(r.headers["authorization"]) or ok_reply())
    g.discover("ref-a")
    token_file.write_text("N" * 40)
    g.discover("ref-a")
    assert seen == [f"Bearer {TOKEN}", "Bearer " + "N" * 40]


@pytest.mark.parametrize("content", [None, "", "short", "caf\u00e9" + "x" * 40, "x" * 300])
def test_missing_empty_short_or_non_ascii_token_is_not_configured_without_the_path(tmp_path, content):
    p = tmp_path / "secret-path-canary"
    if content is not None:
        p.write_text(content, encoding="utf-8")
    called = []
    e = fail_of(make(p, lambda r: called.append(r) or ok_reply()))
    assert e.code == "NOT_CONFIGURED" and not e.retry and not called
    assert "secret-path-canary" not in str(e) + repr(e)


@pytest.mark.parametrize("instance", ["", "Bad", "../x", "a/b", "a" * 65, "-a"])
def test_instance_id_must_match_the_pattern_and_no_request_is_made(token_file, instance):
    called = []
    assert fail_of(make(token_file, lambda r: called.append(r) or ok_reply()), instance).code == "NOT_CONFIGURED" and not called


@pytest.mark.parametrize("status,code,expected,retry", [
    (401, "OPERATOR_AUTH_INVALID", "AUTH_FAILED", False),
    (429, "OPERATOR_AUTH_RATE_LIMITED", "RATE_LIMITED", True),
    (429, "DISCOVERY_TOO_SOON", "RATE_LIMITED", True),
    (404, "INSTANCE_NOT_FOUND", "NOT_FOUND", False),
    (404, None, "NOT_FOUND", False),
    (409, "INSTANCE_NOT_READY", "UNREACHABLE", True),
    (409, "INSTANCE_BUSY", "UNREACHABLE", True),
    (409, "DISCOVERY_RUNNING", "UNREACHABLE", True),
    (413, "DISCOVERY_TOO_LARGE", "TOO_LARGE", False),
    (422, "CAPABILITY_MISSING", "UNSUPPORTED", False),
    (422, "REQUEST_INVALID", "BAD_RESPONSE", True),
    (411, "LENGTH_REQUIRED", "BAD_RESPONSE", True),
    (502, "SOURCE_UNREACHABLE", "UNREACHABLE", True),
    (502, "SOURCE_ERROR", "SOURCE_ERROR", True),
    (502, "SOURCE_AUTH_FAILED", "SOURCE_AUTH_FAILED", False),
    (503, "DISCOVERY_DISABLED", "DISABLED", False),
    (503, None, "UNREACHABLE", True),
    (504, "DISCOVERY_TIMEOUT", "TIMEOUT", True),
    (500, None, "UNREACHABLE", True),
])
def test_each_runtime_status_maps_to_one_error_and_class_without_runtime_text(token_file, status, code, expected, retry):
    e = fail_of(make(token_file, lambda r: err(status, code)))
    assert (e.code, e.retry) == (expected, retry)
    assert "canary" not in str(e) + repr(e)


def test_retry_after_is_carried_and_capped(token_file):
    assert fail_of(make(token_file, lambda r: err(429, "DISCOVERY_TOO_SOON", **{"Retry-After": "600"}))).retry_after == 600
    assert fail_of(make(token_file, lambda r: err(429, None, **{"Retry-After": "99999"}))).retry_after == 900
    assert fail_of(make(token_file, lambda r: err(429, None, **{"Retry-After": "soon"}))).retry_after is None


def started(g):
    return g.runtime_started_at()


def test_runtime_started_at_gets_livez_without_a_token(token_file):
    seen = []
    g = make(token_file, lambda r: seen.append(r) or httpx.Response(200, json={"status": "ok", "started_at": "2026-12-20T10:00:00+00:00"}))
    assert started(g).isoformat() == "2026-12-20T10:00:00+00:00"
    assert (seen[0].method, str(seen[0].url), "authorization" in seen[0].headers) == ("GET", "http://127.0.0.1:18113/livez", False)


@pytest.mark.parametrize("body", [{"status": "ok"}, {"started_at": None}, {"started_at": "yesterday"}, [1], "x"])
def test_runtime_started_at_is_none_when_the_field_is_missing_or_unusable(token_file, body):
    assert started(make(token_file, lambda r: httpx.Response(200, json=body))) is None


@pytest.mark.parametrize("status,expected", [(404, "NOT_FOUND"), (500, "UNREACHABLE"), (302, "BAD_RESPONSE")])
def test_runtime_started_at_maps_errors_to_fixed_codes_and_follows_no_redirect(token_file, status, expected):
    seen = []
    g = make(token_file, lambda r: seen.append(r) or httpx.Response(status, headers={"Location": "http://evil.example/x"}, text="canary"))
    with pytest.raises(GatewayError) as e:
        started(g)
    assert e.value.code == expected and "canary" not in str(e.value) and len(seen) == 1


def test_runtime_started_at_unreachable_and_oversized_reply(token_file):
    def boom(r):
        raise httpx.ConnectError("down")
    with pytest.raises(GatewayError) as e:
        started(make(token_file, boom))
    assert e.value.code == "UNREACHABLE"
    with pytest.raises(GatewayError) as e:
        started(make(token_file, lambda r: httpx.Response(200, content=b"{" + b" " * 70000 + b"}")))
    assert e.value.code == "TOO_LARGE"


def test_a_redirect_is_not_followed(token_file):
    seen = []

    def handler(r):
        seen.append(str(r.url))
        return httpx.Response(302, headers={"Location": "http://evil.example/x"})
    assert fail_of(make(token_file, handler)).code == "BAD_RESPONSE" and len(seen) == 1


def test_connection_errors_are_unreachable_and_tls_errors_are_tls_failed(token_file):
    def refused(r):
        raise httpx.ConnectError("secret host text")

    def tls(r):
        exc = httpx.ConnectError("secret host text")
        exc.__cause__ = ssl.SSLCertVerificationError("secret cert text")
        raise exc
    e = fail_of(make(token_file, refused))
    assert (e.code, e.retry) == ("UNREACHABLE", True) and "secret" not in str(e)
    e = fail_of(make(token_file, tls))
    assert e.code == "TLS_FAILED" and "secret" not in str(e)


def test_a_timeout_is_unreachable(token_file):
    def slow(r):
        raise httpx.ReadTimeout("x")
    assert fail_of(make(token_file, slow)).code == "UNREACHABLE"


def test_the_total_deadline_is_enforced_between_chunks(token_file, monkeypatch):
    clock = iter([0])
    monkeypatch.setattr(gw.time, "monotonic", lambda: next(clock, 1000))   # the deadline is set at 0, every later check is past it
    g = make(token_file, lambda r: httpx.Response(200, content=b'{"snapshot": {}}', headers={"Content-Type": "application/json"}), timeout=700)
    assert fail_of(g).code == "UNREACHABLE"


def test_reply_over_the_cap_is_refused_before_reading(token_file, monkeypatch):
    monkeypatch.setattr(gw, "MAX_REPLY_BYTES", 10)
    assert fail_of(make(token_file, lambda r: ok_reply())).code == "TOO_LARGE"


def test_reply_over_the_cap_is_aborted_while_reading_when_the_length_lies(token_file, monkeypatch):
    monkeypatch.setattr(gw, "MAX_REPLY_BYTES", 10)
    read = []

    def stream():
        for _ in range(100):
            read.append(1)
            yield b"x" * 8
    r = httpx.Response(200, content=stream(), headers={"Content-Type": "application/json", "Content-Length": "5"})
    assert fail_of(make(token_file, lambda req: r)).code == "TOO_LARGE" and len(read) < 100


@pytest.mark.parametrize("make_reply", [
    lambda: httpx.Response(200, content=b"{}", headers={"Content-Type": "text/html"}),
    lambda: httpx.Response(200, content=b"not json", headers={"Content-Type": "application/json"}),
    lambda: httpx.Response(200, content=b'{"snapshot": NaN}', headers={"Content-Type": "application/json"}),
    lambda: httpx.Response(200, content=b"[]", headers={"Content-Type": "application/json"}),
    lambda: httpx.Response(200, content=b'{"snapshot": []}', headers={"Content-Type": "application/json"}),
    lambda: httpx.Response(200, content=b'{"x": 1}', headers={"Content-Type": "application/json"}),
    lambda: httpx.Response(200, content=b'{"snapshot": "\xff"}', headers={"Content-Type": "application/json"}),
    lambda: httpx.Response(200, content=b"[" * 100000 + b"]" * 100000, headers={"Content-Type": "application/json"}),
])
def test_a_bad_200_reply_is_bad_response(token_file, make_reply):
    e = fail_of(make(token_file, lambda r: make_reply()))
    assert (e.code, e.retry) == ("BAD_RESPONSE", True)


def test_a_reply_without_content_length_is_refused(token_file):
    def stream():
        yield b'{"snapshot": {}}'
    r = httpx.Response(200, content=stream(), headers={"Content-Type": "application/json"})
    assert "content-length" not in r.headers and fail_of(make(token_file, lambda req: r)).code == "BAD_RESPONSE"


def test_the_token_is_in_no_log_record_exception_or_repr(token_file, caplog):
    caplog.set_level(logging.DEBUG)
    g = make(token_file, lambda r: err(401, "OPERATOR_AUTH_INVALID"))
    e = fail_of(g)
    ok = make(token_file, lambda r: ok_reply())
    ok.discover("ref-a")
    text = " ".join([str(e), repr(e), repr(g), repr(DiscoverySettings("http://127.0.0.1", str(token_file))), caplog.text])
    assert TOKEN not in text and str(token_file) not in text


def test_every_error_code_has_a_retry_class_and_the_http_client_never_follows_or_trusts_env(token_file, monkeypatch):
    seen = {}
    real = httpx.Client

    def spy(**kw):
        seen.update(kw)
        return real(**kw)
    monkeypatch.setattr(gw.httpx, "Client", spy)
    make(token_file, lambda r: ok_reply()).discover("ref-a")
    assert seen["follow_redirects"] is False and seen["trust_env"] is False
    assert all(isinstance(v, bool) for v in discovery_api.GatewayError.__init__.__globals__["GATEWAY_CODES"].values())


def test_factory_returns_none_without_a_runtime_url_and_a_gateway_with_one(token_file):
    assert discovery_api.http_connector_gateway(DiscoverySettings()) is None
    assert isinstance(discovery_api.http_connector_gateway(DiscoverySettings("http://127.0.0.1:1", str(token_file))), gw.HttpConnectorGateway)


def _container(tmp_path, env):
    from dataclasses import replace

    from app.boxes.config.api import load_settings
    from app.boxes.config.impl.settings import load_discovery_settings
    from app.shell.container import build_container
    from tests.fakes.config import FakeConfig
    from tests.fakes.db import FakeDb
    settings = replace(load_settings({}), discovery=load_discovery_settings(env))
    return build_container(settings, overrides={"config": FakeConfig(), "db": FakeDb()})


def test_container_wires_the_gateway_only_when_the_runtime_is_configured(tmp_path):
    off = _container(tmp_path, {})
    assert off.discovery._attempts._gateway is None and off.health()["discovery"].status in ("ok", "down")   # health is unchanged
    tf = tmp_path / "t"
    tf.write_text("x" * 40)
    on = _container(tmp_path, {"ANZMA_DISCOVERY_RUNTIME_URL": "http://127.0.0.1:18113", "ANZMA_DISCOVERY_TOKEN_FILE": str(tf)})
    assert isinstance(on.discovery._attempts._gateway, gw.HttpConnectorGateway)
