"""Phase 1: Reference REST failures carry an SDK ``ErrorCategory``. Messages, types and retry behaviour are unchanged
(the golden baseline and ``test_reference_rest_g1.py`` still pin those); credentials never appear in a message or category.
Offline: a configurable loopback server and a patched ``urlopen`` for the Core push.
"""
from __future__ import annotations

import io
import json
import threading
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import pytest

from connectors.engine.errors import ConnectorError
from connectors.reference_rest import connector as rest
from connectors.sdk import ErrorCategory, classify_exception

TOKEN = "category-secret-token"
WINDOW = ("2026-11-01T00:00:00Z", "2026-11-07T00:00:00Z")
GOOD_ITEM = {"id": "e1", "asset_external_id": "A1", "event_type": "DOOR_OPENED", "observed_at": "2026-11-02T00:00:00Z"}


class Upstream:
    """Answers every request with the configured status and JSON/raw body."""
    status, body = 200, b"{}"


@pytest.fixture()
def upstream():
    state = type("S", (Upstream,), {})

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(state.status)
            self.send_header("Content-Length", str(len(state.body)))
            self.end_headers()
            self.wfile.write(state.body)

        def log_message(self, *a):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    state.url = f"http://127.0.0.1:{httpd.server_port}"
    try:
        yield state
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=2)


def fail(call) -> ConnectorError:
    with patch.object(rest.time, "sleep", lambda s: None), pytest.raises(ConnectorError) as caught:
        call()
    return caught.value


def read(state, **kw):
    return lambda: rest.ReferenceRESTConnector(state.url, TOKEN, retries=0, **kw).read_events(*WINDOW, limit=5)


def reply(state, status=200, body=None):
    state.status = status
    state.body = body if isinstance(body, bytes) else json.dumps(body if body is not None else {}).encode()


@pytest.mark.parametrize("status,category", [
    (401, ErrorCategory.AUTHENTICATION), (403, ErrorCategory.AUTHORIZATION), (429, ErrorCategory.RATE_LIMITED),
    (503, ErrorCategory.CONNECTION), (404, ErrorCategory.PROTOCOL)])
def test_upstream_http_statuses_are_classified_and_the_message_is_unchanged(upstream, status, category):
    reply(upstream, status)
    err = fail(read(upstream))
    assert err.category is category and str(err) == f"upstream returned HTTP {status}"


@pytest.mark.parametrize("body,category,message", [
    (b"not json", ErrorCategory.INVALID_SOURCE_DATA, "upstream returned invalid JSON"),
    (b"[1]", ErrorCategory.PROTOCOL, "upstream response must be an object"),
    ({"complete": True}, ErrorCategory.PROTOCOL, "upstream page omitted items or exceeded the requested limit"),
    ({"items": [1], "complete": True}, ErrorCategory.PROTOCOL, "upstream page contains a non-object event"),
    ({"items": [{**GOOD_ITEM, "event_type": 5}], "complete": True}, ErrorCategory.PROTOCOL, "upstream event_type must be a string"),
    ({"items": [{**GOOD_ITEM, "event_type": "NOPE"}], "complete": True}, ErrorCategory.INVALID_SOURCE_DATA,
     "upstream returned an unsupported event type"),
    ({"items": [{**GOOD_ITEM, "details": 3}], "complete": True}, ErrorCategory.INVALID_SOURCE_DATA, "source event details must be an object"),
    ({"items": [GOOD_ITEM]}, ErrorCategory.PROTOCOL, "upstream page omitted or provided invalid completeness metadata"),
])
def test_upstream_content_problems_are_classified(upstream, body, category, message):
    reply(upstream, 200, body)
    err = fail(read(upstream))
    assert err.category is category and str(err) == message


def test_an_unreachable_upstream_is_a_connection_failure():
    err = fail(lambda: rest.ReferenceRESTConnector("http://127.0.0.1:1", TOKEN, retries=0, timeout=1).read_events(*WINDOW, limit=5))
    assert err.category is ErrorCategory.CONNECTION and str(err) == "upstream request failed after bounded retries"


def test_a_timeout_is_classified_as_a_timeout():
    with patch.object(rest, "_opener", side_effect=TimeoutError("x")):
        err = fail(lambda: rest._request("http://127.0.0.1:1/x", TOKEN, retries=0))
    assert err.category is ErrorCategory.TIMEOUT


def test_the_response_size_and_speed_limits_are_classified():
    class Big:
        def __init__(self): self.n = 0
        def read(self, size):
            return b"x" * size
    assert fail(lambda: rest._read_capped(Big(), 1e18)).category is ErrorCategory.PROTOCOL
    class Slow:
        def read(self, size): return b"x"
    assert fail(lambda: rest._read_capped(Slow(), 0)).category is ErrorCategory.TIMEOUT


def test_unsupported_filters_are_an_unsupported_capability_and_caller_argument_errors_stay_unclassified():
    connector = rest.ReferenceRESTConnector("http://127.0.0.1:1", TOKEN)
    assert fail(lambda: connector.read_events(*WINDOW, filters={"a": 1})).category is ErrorCategory.UNSUPPORTED_CAPABILITY
    assert fail(lambda: connector.read_events(*WINDOW, limit=0)).category is None
    assert classify_exception(fail(lambda: connector.read_events(*WINDOW, limit=0))) is ErrorCategory.UNCLASSIFIED


@pytest.mark.parametrize("event", [
    {**GOOD_ITEM, "observed_at": "garbage"}, {**GOOD_ITEM, "observed_at": "2026-11-02T00:00:00+02:00"},
    {**GOOD_ITEM, "id": ""}, {**GOOD_ITEM, "asset_external_id": 7}, {**GOOD_ITEM, "event_type": "NOPE"}, 5])
def test_canonical_batch_refusals_are_invalid_source_data(event):
    err = fail(lambda: rest.canonical_batch([event], "S", "B"))
    assert err.category is ErrorCategory.INVALID_SOURCE_DATA


def push(error):
    with patch.object(rest.urllib.request, "urlopen", side_effect=error):
        return fail(lambda: rest.push_to_core("http://127.0.0.1:1", TOKEN, {"records": []}))


def http_error(code):
    return urllib.error.HTTPError("http://x", code, "m", {}, io.BytesIO(b""))


@pytest.mark.parametrize("code,category", [
    (401, ErrorCategory.AUTHENTICATION), (403, ErrorCategory.AUTHORIZATION), (422, ErrorCategory.CORE_REJECTED),
    (409, ErrorCategory.CORE_REJECTED), (429, ErrorCategory.RATE_LIMITED), (503, ErrorCategory.CONNECTION)])
def test_core_push_http_statuses(code, category):
    err = push(http_error(code))
    assert err.category is category and str(err) == f"Core ingestion returned HTTP {code}"


def test_core_push_transport_failure_and_core_response_problems():
    assert push(urllib.error.URLError("down")).category is ErrorCategory.CONNECTION
    assert push(urllib.error.URLError("down")).__str__() == "Core ingestion request failed after bounded retries"
    for result, message in (({}, "Core ingestion response omitted record counts"),
                            ({"counts": {"rejected": -1}}, "Core ingestion response contains invalid rejection counts"),
                            ({"counts": {"rejected": 0}, "status": "NOPE"}, "Core ingestion response has an unexpected batch status")):
        err = fail(lambda r=result: rest.require_full_acceptance(r))
        assert err.category is ErrorCategory.PROTOCOL and str(err) == message
    err = fail(lambda: rest.require_full_acceptance({"counts": {"rejected": 2}, "batch_id": "b1"}))
    assert err.category is ErrorCategory.CORE_REJECTED and str(err) == "Core rejected 2 record(s) in batch b1; source sync is incomplete"


def test_no_category_or_message_carries_the_credential(upstream):
    for status in (401, 403, 500):
        reply(upstream, status)
        err = fail(read(upstream))
        assert TOKEN not in str(err) and TOKEN not in repr(err) and TOKEN not in err.category.value
