"""Slice 2b.5: POST /v1/instances/{id}/discover and the discovery token. A fake service stands in for the runtime (these run on Windows too)."""
import json
import logging
import socket

import pytest

from connectors.runtime import operator_api
from connectors.runtime.discovery import DiscoveryError, _ERRORS
from connectors.runtime.operator_api import ACTIONS, OperatorServer
from connectors.runtime.service import RuntimeService, ServiceConfig, ServiceConfigError
from connectors.runtime.registry import ConnectorRegistry
from tests.fixtures.service_support import TOKEN

DTOKEN = "d" * 40
CANARY = "canary-vendor-text-5519"
AUDIT = "anzma.connectors.audit"


class FakeService:
    def __init__(self):
        self.outcome, self.actions = {"assets": []}, []

    def discover(self, instance_id):
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return self.outcome

    def snapshot(self):
        return {"instances": []}

    def started_at(self):
        return "2026-12-20T10:00:00+00:00"

    def instance_snapshot(self, instance_id):
        return {"instance_id": instance_id}

    def action(self, instance_id, name):
        self.actions.append((instance_id, name))
        return {"instance": {"instance_id": instance_id}}


@pytest.fixture
def server():
    fake = FakeService()
    srv = OperatorServer(fake, TOKEN, "127.0.0.1", 0, discovery_token=DTOKEN)
    srv.start()
    yield fake, srv
    srv.stop()


def raw(srv, head: bytes, body: bytes = b""):
    """Send exact bytes; return (list of (status, headers-text, body-text), one per HTTP response seen before the connection closed)."""
    with socket.create_connection(("127.0.0.1", srv.port), timeout=5) as sock:
        sock.sendall(head + b"\r\n\r\n" + body)
        data = b""
        while chunk := sock.recv(65536):
            data += chunk
    parts = data.split(b"HTTP/1.0 ")[1:] or data.split(b"HTTP/1.1 ")[1:]
    return [(int(p[:3]), p.decode(errors="replace")) for p in parts]


def post(srv, path="/v1/instances/site-a/discover", token=TOKEN, body=b"", length="auto", method="POST"):
    auth = f"\r\nAuthorization: Bearer {token}" if token is not None else ""
    cl = f"\r\nContent-Length: {len(body) if length == 'auto' else length}" if length is not None else ""
    return raw(srv, f"{method} {path} HTTP/1.1\r\nHost: x{auth}{cl}".encode(), body)


def one(responses):
    assert len(responses) == 1, responses       # exactly one response on the connection
    status, text = responses[0]
    return status, text, json.loads(text.split("\r\n\r\n", 1)[1]) if "\r\n\r\n" in text else None


def get(srv, path, token=TOKEN):
    auth = f"\r\nAuthorization: Bearer {token}" if token is not None else ""
    return one(raw(srv, f"GET {path} HTTP/1.1\r\nHost: x{auth}".encode()))


def test_200_returns_the_snapshot_and_both_tokens_are_accepted(server):
    fake, srv = server
    for token in (DTOKEN, TOKEN):                                   # O1: the operator token also works here
        status, text, body = one(post(srv, token=token))
        assert status == 200 and body == {"snapshot": {"assets": []}}
        assert "content-type: application/json" in text.lower() and "cache-control: no-store" in text.lower()


@pytest.mark.parametrize("code", sorted(set(_ERRORS) - {"DISCOVERY_DISABLED"}))
def test_every_discovery_code_has_its_status_fixed_message_and_retry_after(server, code):
    fake, srv = server
    fake.outcome = DiscoveryError(code, 42 if code == "DISCOVERY_TOO_SOON" else 0)
    status, text, body = one(post(srv))
    assert status == _ERRORS[code][0] and body == {"detail": {"code": code, "message": _ERRORS[code][1]}}
    assert ("retry-after: 42" in text.lower()) == (code == "DISCOVERY_TOO_SOON")


def test_discovery_disabled_is_503_after_authentication_and_the_discovery_token_cannot_authenticate():
    srv = OperatorServer(FakeService(), TOKEN, "127.0.0.1", 0)       # no discovery token configured
    srv.start()
    try:
        status, _, body = one(post(srv, token=TOKEN))
        assert (status, body["detail"]["code"]) == (503, "DISCOVERY_DISABLED")
        assert one(post(srv, token=""))[0] == 401 and one(post(srv, token=None))[0] == 401
    finally:
        srv.stop()


def test_unknown_instance_unknown_path_and_unexpected_failures(server):
    fake, srv = server
    fake.outcome = KeyError("x")
    assert one(post(srv))[2]["detail"]["code"] == "INSTANCE_NOT_FOUND"
    assert one(post(srv, path="/v1/instances/Bad_ID/discover"))[2]["detail"]["code"] == "NOT_FOUND"
    assert one(post(srv, path="/v1/instances/site-a/discover/x"))[0] == 404
    fake.outcome = RuntimeError(CANARY)
    status, text, body = one(post(srv))
    assert status == 500 and CANARY not in text
    assert post(srv, path="/v1/instances/Bad_ID/discover", token="w" * 40)[0][0] == 401         # authentication comes before 404


def test_body_rules(server):
    fake, srv = server
    assert one(post(srv, body=b""))[0] == 200 and one(post(srv, body=b"{}"))[0] == 200
    assert one(post(srv, length=None))[0] == 200                      # a missing Content-Length is an empty body
    assert one(post(srv, body=b'{"a":1}'))[2]["detail"]["code"] == "REQUEST_INVALID"
    assert one(post(srv, body=b"x" * 1025))[2]["detail"]["code"] == "REQUEST_TOO_LARGE"
    assert one(post(srv, length="abc"))[2]["detail"]["code"] == "LENGTH_REQUIRED"


def test_unauthenticated_bad_length_or_big_body_gets_exactly_one_response_401(server, monkeypatch):
    fake, srv = server
    monkeypatch.setattr(operator_api, "MAX_FAILURES", 1000)           # six wrong tokens on purpose; the limiter has its own test
    for kwargs in ({"length": "abc"}, {"body": b"x" * 5000}, {"length": "-1"}):
        for path in ("/v1/instances/site-a/discover", "/v1/instances/site-a/stop"):
            status, _, body = one(post(srv, path=path, token="w" * 40, **kwargs))
            assert (status, body["detail"]["code"]) == (401, "OPERATOR_AUTH_INVALID")
    assert fake.actions == []


def test_the_discovery_token_is_refused_403_on_every_other_route_and_the_403_is_not_a_failure(server):
    fake, srv = server
    for action in ACTIONS:
        status, _, body = one(post(srv, path=f"/v1/instances/site-a/{action}", token=DTOKEN))
        assert (status, body["detail"]["code"]) == (403, "TOKEN_SCOPE_DENIED")
    for path in ("/v1/instances", "/v1/instances/site-a", "/anything"):
        assert get(srv, path, DTOKEN)[0] == 403
    assert one(post(srv, path="/v1/instances/site-a/stop", token=DTOKEN, method="PUT"))[0] == 403
    assert fake.actions == [] and "discover" not in ACTIONS
    assert one(post(srv, token=DTOKEN))[0] == 200                       # 12 refusals above never locked the caller out
    assert get(srv, "/livez", None)[0] == 200                           # livez needs no token
    assert one(post(srv, path="/v1/instances/site-a/stop", token=TOKEN))[0] == 200 and fake.actions == [("site-a", "stop")]


def test_head_and_options_get_the_same_authenticated_single_response_and_no_python_version(server):
    fake, srv = server
    for method in ("HEAD", "OPTIONS"):
        assert post(srv, token="w" * 40, method=method)[0][0] == 401
        assert post(srv, token=DTOKEN, method=method)[0][0] == 403
        status, text = post(srv, token=TOKEN, method=method)[0]
        assert status == 405 and "Python/" not in text and "server: anzmaconnectorruntime/1.0" in text.lower()


def test_the_discovery_token_file_is_stripped_like_cores_copy(tmp_path):
    from connectors.runtime.service import create_service
    from connectors.runtime.config import InMemorySecretStore
    env = {"ANZMA_RUNTIME_CONFIG_DIR": str(tmp_path), "ANZMA_RUNTIME_STATE_DIR": str(tmp_path), "ANZMA_CORE_URL": "http://127.0.0.1:8000", "ANZMA_SECRETS_DIR": "x"}
    for raw in (DTOKEN + " ", DTOKEN + "\n\n", " \t" + DTOKEN):
        service = create_service(ServiceConfig.from_env(env), ConnectorRegistry(), InMemorySecretStore({"operator_token": TOKEN, "discovery_token": raw}))
        assert service._discovery_token == DTOKEN


def test_five_wrong_tokens_lock_out_even_the_right_one(server):
    fake, srv = server
    for _ in range(5):
        assert one(post(srv, token="w" * 40))[0] == 401
    status, _, body = one(post(srv, token=DTOKEN))
    assert (status, body["detail"]["code"]) == (429, "OPERATOR_AUTH_RATE_LIMITED")


def test_both_secrets_are_compared_on_every_request(server, monkeypatch):
    seen = []
    real = operator_api.hmac.compare_digest
    monkeypatch.setattr(operator_api.hmac, "compare_digest", lambda a, b: seen.append(b) or real(a, b))
    one(post(server[1], token=TOKEN))
    assert seen == [TOKEN.encode(), DTOKEN.encode()]


def test_a_reply_over_the_cap_is_refused_whole(server, monkeypatch):
    fake, srv = server
    monkeypatch.setattr(operator_api, "REPLY_CAP_BYTES", 10)
    status, _, body = one(post(srv))
    assert (status, body["detail"]["code"]) == (413, "DISCOVERY_TOO_LARGE")


def test_the_audit_line_has_the_fixed_fields_and_no_secret(server, caplog):
    fake, srv = server
    with caplog.at_level(logging.INFO):
        one(post(srv, token=DTOKEN))
        fake.outcome = DiscoveryError("DISCOVERY_TOO_SOON", 5)
        one(post(srv, token=TOKEN))
        one(post(srv, path="/v1/instances/site-a/stop", token=DTOKEN))
    lines = [r.getMessage() for r in caplog.records if r.name == AUDIT]
    assert lines == [
        "audit event=operator.discover actor=discovery action=walk instance=site-a outcome=ok status=200 caller=127.0.0.1",
        "audit event=operator.discover actor=operator action=walk instance=site-a outcome=rate_limited status=429 caller=127.0.0.1",
        "audit event=operator.auth_failure actor=- action=action instance=- outcome=denied status=403 caller=127.0.0.1"]
    assert all(t not in r.getMessage() for r in caplog.records for t in (TOKEN, DTOKEN))


def test_the_service_refuses_equal_or_weak_tokens_and_the_walk_setting_is_range_checked(tmp_path):
    def build(discovery):
        return RuntimeService(str(tmp_path), str(tmp_path), ConnectorRegistry(), None, None, operator_token=TOKEN, discovery_token=discovery)
    for bad in (TOKEN, "short"):
        with pytest.raises(ServiceConfigError) as caught:
            build(bad)
        assert TOKEN not in str(caught.value)
    assert build("")._discovery_token == "" and build(DTOKEN)._discovery_token == DTOKEN
    env = {"ANZMA_RUNTIME_CONFIG_DIR": "c", "ANZMA_RUNTIME_STATE_DIR": "s", "ANZMA_CORE_URL": "http://127.0.0.1:8000", "ANZMA_SECRETS_DIR": "x"}
    assert ServiceConfig.from_env(env).discovery_walk_seconds == 600
    for value in ("29", "3601", "abc"):
        with pytest.raises(ServiceConfigError, match="ANZMA_DISCOVERY_WALK_SECONDS"):
            ServiceConfig.from_env({**env, "ANZMA_DISCOVERY_WALK_SECONDS": value})
