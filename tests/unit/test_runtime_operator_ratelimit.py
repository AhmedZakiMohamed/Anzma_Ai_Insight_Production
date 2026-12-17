"""Wrong operator tokens are limited per client address: 429 with Retry-After, audited without the token, correct tokens below the limit unaffected.
Runs against the operator server with a fake service (no state directory, so it also runs where the runtime itself cannot)."""
import http.client
import json
import logging
import time

import pytest

from connectors.runtime import operator_api
from connectors.runtime.operator_api import FailureLimiter, OperatorServer

TOKEN = "t" * 40


class FakeService:
    def snapshot(self):
        return {"instances": []}


@pytest.fixture
def server():
    s = OperatorServer(FakeService(), TOKEN, "127.0.0.1", 0)
    s.start()
    yield s
    s.stop()


def get(server, token):
    c = http.client.HTTPConnection("127.0.0.1", server.port, timeout=10)
    try:
        c.request("GET", "/v1/instances", headers={"Authorization": f"Bearer {token}"})
        r = c.getresponse()
        return r.status, r.getheader("Retry-After"), json.loads(r.read())
    finally:
        c.close()


def test_five_wrong_tokens_then_429_with_retry_after_even_for_the_right_token(server, caplog):
    with caplog.at_level(logging.INFO, logger="anzma.connectors.audit"):
        assert [get(server, "wrong-" + str(i))[0] for i in range(5)] == [401] * 5
        status, retry, body = get(server, "wrong-again")
        assert status == 429 and body["detail"]["code"] == "OPERATOR_AUTH_RATE_LIMITED" and 1 <= int(retry) <= 61
        assert get(server, TOKEN)[0] == 429                      # a locked-out address cannot keep guessing
    audit = "\n".join(r.getMessage() for r in caplog.records)
    assert "status=429" in audit and "rate_limited" in audit and "wrong-" not in audit and TOKEN not in audit


def test_successful_authentication_is_unaffected_below_the_limit(server):
    for _ in range(4):
        assert get(server, "wrong")[0] == 401
    for _ in range(20):
        assert get(server, TOKEN)[0] == 200                      # successes are never counted


def test_the_window_expires_and_memory_stays_bounded(monkeypatch):
    now = [0.0]
    limiter = FailureLimiter(clock=lambda: now[0])
    for _ in range(operator_api.MAX_FAILURES):
        limiter.record_failure("10.0.0.1")
    assert limiter.retry_after("10.0.0.1") > 0 and limiter.retry_after("10.0.0.2") == 0
    now[0] += operator_api.FAILURE_WINDOW_SECONDS + 1
    assert limiter.retry_after("10.0.0.1") == 0
    monkeypatch.setattr(operator_api, "MAX_TRACKED_CLIENTS", 10)
    for i in range(50):
        limiter.record_failure(f"10.1.0.{i}")
    assert len(limiter._failures) <= 10


def test_a_rate_limited_post_is_one_auth_failure_record_and_no_operator_action(server, caplog):
    def post(token):
        c = http.client.HTTPConnection("127.0.0.1", server.port, timeout=10)
        try:
            c.request("POST", "/v1/instances/abc/start", headers={"Authorization": f"Bearer {token}", "Content-Length": "0"})
            return c.getresponse().status
        finally:
            c.close()
    assert [post("wrong") for _ in range(5)] == [401] * 5
    time.sleep(0.5)                                  # let the last 401 audit line land before we start counting
    with caplog.at_level(logging.INFO, logger="anzma.connectors.audit"):
        caplog.clear()
        assert post("wrong") == 429
        time.sleep(0.5)                              # the server writes the audit line just after the response
    lines = [r.getMessage() for r in caplog.records if "audit event=" in r.getMessage()]
    assert len(lines) == 1 and "event=operator.auth_failure" in lines[0] and "rate_limited" in lines[0]
    assert not any("operator.action" in line for line in lines)
