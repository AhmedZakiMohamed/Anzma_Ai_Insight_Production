"""Transport trace: connect vs read timeout and per-exchange timing in the probe result rows.
No network: the adapter's parent `send` is replaced by fakes; nothing is ever connected to."""
from __future__ import annotations

import pytest

# EBO tests need zeep and requests (connectors/ebo_ews/requirements.txt); skipped when they are not installed
requests = pytest.importorskip("requests")
from requests.adapters import HTTPAdapter  # noqa: E402

from connectors.ebo_ews import client as cl
from connectors.ebo_ews import ops_probe as op
from connectors.ebo_ews import ops_request as rq
from connectors.ebo_ews.config import EboConfig

CONFIG = EboConfig(base_url="https://ebo.example.test", user="u", password="p")
ONE = "01/Synth/Plant/Asset1/Temp"


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def session_with(trace, clock, behaviours):
    """A real requests.Session whose connection layer is scripted; each behaviour is an exception, a status code, or (seconds, one of those)."""
    script = iter(behaviours)

    def fake_send(self, request, **kw):
        step = next(script)
        if isinstance(step, tuple):
            clock.t += step[0]
            step = step[1]
        if isinstance(step, BaseException):
            raise step
        resp = requests.Response()
        resp.status_code = step
        resp.request = request
        return resp

    s = requests.Session()
    s.mount("https://", cl._tracing_adapter(trace, clock))
    return s, fake_send


def post(session, headers=None):
    return session.post("https://ebo.example.test/x", data=b"x", headers=headers or {}, timeout=30)


def test_connect_and_read_timeouts_are_told_apart_with_their_timing(monkeypatch):
    trace, clock = [], Clock()
    s, fake = session_with(trace, clock, [(30.0, requests.exceptions.ConnectTimeout()), (12.5, requests.exceptions.ReadTimeout())])
    monkeypatch.setattr(HTTPAdapter, "send", fake)
    for _ in range(2):
        with pytest.raises(requests.exceptions.Timeout):
            post(s)
    assert [(t["n"], t["outcome"], t["seconds"]) for t in trace] == [(1, "connect_timeout", 30.0), (2, "read_timeout", 12.5)]


def test_the_digest_handshake_shows_two_exchanges_and_the_timeout_after_it(monkeypatch):
    trace, clock = [], Clock()
    s, fake = session_with(trace, clock, [(0.05, 401), (30.0, requests.exceptions.ReadTimeout())])
    monkeypatch.setattr(HTTPAdapter, "send", fake)
    post(s)
    with pytest.raises(requests.exceptions.ReadTimeout):
        post(s, {"Authorization": "Digest x"})
    assert [(t["outcome"], t["digest_leg"]) for t in trace] == [("http_401", False), ("read_timeout", True)]


def test_other_failures_are_classified_and_status_codes_recorded(monkeypatch):
    trace, clock = [], Clock()
    s, fake = session_with(trace, clock, [requests.exceptions.ConnectionError(), requests.exceptions.Timeout(), ValueError("x"), 200, 500])
    monkeypatch.setattr(HTTPAdapter, "send", fake)
    for _ in range(3):
        with pytest.raises(Exception):
            post(s)
    post(s), post(s)
    assert [t["outcome"] for t in trace] == ["connection_error", "timeout_unspecified", "error_ValueError", "http_200", "http_500"]


def test_trace_entries_hold_timing_and_outcome_only(monkeypatch):
    trace, clock = [], Clock()
    s, fake = session_with(trace, clock, [200])
    monkeypatch.setattr(HTTPAdapter, "send", fake)
    post(s, {"Authorization": "secret-value"})
    assert set(trace[0]) == {"n", "seconds", "outcome", "digest_leg"} and "secret-value" not in str(trace) and "ebo.example" not in str(trace)


def test_the_client_derives_the_timeout_phase_from_the_last_exchange_and_take_trace_clears():
    c = cl.ZeepEwsClient(CONFIG)
    c._trace.append({"n": 1, "seconds": 30.0, "outcome": "connect_timeout", "digest_leg": False})
    assert c._timeout().phase == "connect"
    c._trace.append({"n": 2, "seconds": 30.0, "outcome": "read_timeout", "digest_leg": True})
    assert c._timeout().phase == "read"
    c._trace.append({"n": 3, "seconds": 1.0, "outcome": "timeout_unspecified", "digest_leg": True})
    assert c._timeout().phase is None
    assert len(c.take_trace()) == 3 and c.take_trace() == [] and c._timeout().phase is None
    assert cl.EwsTimeout().phase is None and str(cl.EwsTimeout()) == "request timed out"


# ----------------------------------------------------------------------------- result rows
class FakeClient:
    def __init__(self, script):
        self.script, self.calls, self.pending = list(script), 0, []

    def read_raw(self, request):
        self.calls += 1
        trace, outcome = self.script.pop(0)
        self.pending = trace
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    def take_trace(self):
        out, self.pending = self.pending, []
        return out


def test_timeout_rows_carry_phase_and_exchanges_and_the_retry_budget_is_unchanged():
    ex = [{"n": 1, "seconds": 0.05, "outcome": "http_401", "digest_leg": False}, {"n": 2, "seconds": 30.0, "outcome": "read_timeout", "digest_leg": True}]
    c = FakeClient([(ex, cl.EwsTimeout("t", "read")), (ex[:1] + [{"n": 2, "seconds": 30.0, "outcome": "connect_timeout", "digest_leg": True}], cl.EwsTimeout("t", "connect"))])
    clock = iter([0.0, 31.0, 40.0, 71.5])
    rows = op.run_ops_probe(c, rq.build_single_value_request(ONE), sleep=lambda s: None, clock=lambda: next(clock))
    assert c.calls == 2 and [r["outcome"] for r in rows] == ["request_timeout"] * 2
    assert [r["timeout_phase"] for r in rows] == ["read", "connect"]
    assert rows[0]["http_exchanges"] == ex and rows[0]["seconds"] == 31.0 and rows[0]["seconds_outside_http"] == 0.95
    assert "raw_response" not in rows[0]


def test_a_timeout_without_a_known_phase_is_recorded_as_unknown_and_clients_without_a_trace_still_work():
    class Bare:
        def read_raw(self, request):
            raise cl.EwsTimeout()

    rows = op.run_ops_probe(Bare(), rq.build_single_value_request(ONE), sleep=lambda s: None)
    assert [r["timeout_phase"] for r in rows] == ["unknown", "unknown"] and "http_exchanges" not in rows[0]


def test_successful_rows_also_carry_the_exchanges():
    ex = [{"n": 1, "seconds": 0.1, "outcome": "http_200", "digest_leg": True}]
    rows = op.run_ops_probe(FakeClient([(ex, {"GetValuesItems": {"ValueItem": []}})]), rq.build_single_value_request(ONE))
    assert rows[0]["outcome"] == "ok" and rows[0]["http_exchanges"] == ex and "timeout_phase" not in rows[0]


def test_each_attempt_gets_only_its_own_exchanges_after_take_trace(monkeypatch):
    """Regression: the adapter must keep appending to the list the client clears, or a later attempt's exchange lands in an earlier row."""
    c, clock = cl.ZeepEwsClient(CONFIG), Clock()
    s, fake = session_with(c._trace, clock, [(30.0, requests.exceptions.ConnectTimeout()), (30.0, requests.exceptions.ConnectTimeout())])
    monkeypatch.setattr(HTTPAdapter, "send", fake)
    with pytest.raises(requests.exceptions.Timeout):
        post(s)
    first = c.take_trace()
    with pytest.raises(requests.exceptions.Timeout):
        post(s)
    second = c.take_trace()
    assert [t["n"] for t in first] == [1] and [t["n"] for t in second] == [1] and first is not second
    assert len(first) == 1                                     # the second attempt did not alias into the first
