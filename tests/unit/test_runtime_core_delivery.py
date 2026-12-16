"""Runtime -> Core delivery behaviour, offline (loopback HTTP to a scripted stub, NOT the real Core; see tests/integration/test_runtime_core_e2e.py).

Covers: bounded retry that re-sends the SAME batch (same batch_id), Retry-After, no retry for final statuses, the plain-HTTP
allow-list, and the per-instance Core key (a Core key belongs to one source).
"""
from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from connectors.runtime import ConfigurationError, HttpCoreSink, InMemorySecretStore, InstanceConfig, RuntimeEngine, SyncOutcome
from connectors.runtime.instance_files import config_digest
from connectors.sdk import ConnectorFailure, ErrorCategory
from tests.fixtures.runtime_stubs import stub_registration
from connectors.runtime.registry import ConnectorRegistry

KEY = "azk_aaaaaaaaaaaa_" + "k" * 40
BATCH = {"contract_version": "1.0", "batch_id": "0b0a5f3e-0000-4000-8000-000000000001", "sent_at": "2026-12-14T12:00:00Z",
         "source": {"source_code": "s", "connector": {"name": "c", "version": "1"}}, "building_code": "B", "delivery_mode": "LIVE", "records": []}
OK = {"status": "ACCEPTED", "batch_id": BATCH["batch_id"], "counts": {"received": 0, "accepted": 0, "duplicate": 0, "rejected": 0}}
NOW = datetime(2026, 12, 14, 12, 0, 0, tzinfo=timezone.utc)


class Scripted(BaseHTTPRequestHandler):
    script: list = []          # [(status, headers)] consumed per request; an empty script answers 200
    seen: list = []            # (authorization, body)

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        type(self).seen.append((self.headers.get("Authorization"), body))
        status, headers = type(self).script.pop(0) if type(self).script else (200, {})
        payload = json.dumps(OK if status == 200 else {"error": {"code": "X"}}).encode()
        self.send_response(status)
        for k, v in headers.items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *a):
        pass


@pytest.fixture()
def core():
    Scripted.script, Scripted.seen = [], []
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Scripted)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()
    httpd.server_close()


def sink(url, sleeps, **kw):
    return HttpCoreSink(url, KEY, sleep=sleeps.append, **kw)


def test_a_transient_failure_is_retried_with_the_identical_body_and_then_succeeds(core):
    Scripted.script = [(503, {}), (500, {})]
    sleeps = []
    assert dict(sink(core, sleeps).submit(BATCH))["status"] == "ACCEPTED"
    assert sleeps == [1, 2]
    assert len(Scripted.seen) == 3 and len({body for _, body in Scripted.seen}) == 1       # same bytes, so the same batch_id: a replay, never a duplicate
    assert {auth for auth, _ in Scripted.seen} == {"Bearer " + KEY}


def test_retry_after_is_honoured_and_capped(core):
    Scripted.script = [(429, {"Retry-After": "3"}), (429, {"Retry-After": "600"})]
    sleeps = []
    sink(core, sleeps).submit(BATCH)
    assert sleeps == [3, 8]


@pytest.mark.parametrize("status,category", [(401, ErrorCategory.AUTHENTICATION), (403, ErrorCategory.AUTHORIZATION),
                                             (400, ErrorCategory.CORE_REJECTED), (422, ErrorCategory.CORE_REJECTED)])
def test_final_statuses_are_never_retried(core, status, category):
    Scripted.script = [(status, {})]
    sleeps = []
    with pytest.raises(ConnectorFailure) as caught:
        sink(core, sleeps).submit(BATCH)
    assert caught.value.category == category and sleeps == [] and len(Scripted.seen) == 1


def test_a_persistent_outage_gives_up_after_the_bounded_attempts_as_a_connection_failure(core):
    Scripted.script = [(503, {})] * 10
    sleeps = []
    with pytest.raises(ConnectorFailure) as caught:
        sink(core, sleeps, retries=2).submit(BATCH)
    assert caught.value.category == ErrorCategory.CONNECTION and len(Scripted.seen) == 3 and sleeps == [1, 2]
    assert KEY not in str(caught.value)


def test_an_unreachable_core_is_retried_and_reported_without_the_key():
    sleeps = []
    with pytest.raises(ConnectorFailure) as caught:
        HttpCoreSink("http://127.0.0.1:1", KEY, timeout=1, sleep=sleeps.append).submit(BATCH)
    assert caught.value.category == ErrorCategory.CONNECTION and sleeps == [1, 2] and KEY not in str(caught.value)


def test_retries_can_be_switched_off_and_are_validated(core):
    Scripted.script = [(503, {})]
    with pytest.raises(ConnectorFailure):
        sink(core, [], retries=0).submit(BATCH)
    assert len(Scripted.seen) == 1
    for bad in (-1, 6, True, 1.5):
        with pytest.raises(ValueError):
            HttpCoreSink(core, KEY, retries=bad)


def test_plain_http_is_loopback_only_unless_the_host_is_explicitly_allowed():
    with pytest.raises(ValueError, match="HTTPS"):
        HttpCoreSink("http://api:8000", KEY)
    with pytest.raises(ValueError, match="HTTPS"):
        HttpCoreSink("http://api:8000", KEY, allow_http_hosts=["other"])
    HttpCoreSink("http://api:8000", KEY, allow_http_hosts=["API"])
    HttpCoreSink("https://core.example.com", KEY)


def test_a_batch_that_is_not_contract_1_0_is_refused_before_it_leaves(core):
    with pytest.raises(ConnectorFailure) as caught:
        sink(core, []).submit({**BATCH, "contract_version": "2.0"})
    assert caught.value.category == ErrorCategory.CORE_REJECTED and Scripted.seen == []


# ------------------------------------------------------------------------------------------------ per-instance key
def engine_with(registry_sync, store, *, factory):
    registry = ConnectorRegistry()
    registry.register(stub_registration("stub.one", sync=registry_sync))
    return RuntimeEngine(registry, store, None, sink_factory=factory, clock=lambda: NOW)


def test_each_instance_sends_with_its_own_core_key(core):
    keys = {"key-a": "azk_aaaaaaaaaaaa_" + "a" * 40, "key-b": "azk_bbbbbbbbbbbb_" + "b" * 40}

    def job(ctx):
        ctx.sink.submit(BATCH)
        return SyncOutcome(True, 1, "sent")
    engine = engine_with(job, InMemorySecretStore({**keys, "vendor": "v"}), factory=lambda key: HttpCoreSink(core, key, sleep=lambda s: None))
    for name, ref in (("one", "key-a"), ("two", "key-b")):
        engine.add_instance(InstanceConfig(name, "stub.one", {"endpoint": "e"}, {"key": "vendor"}, 60.0, core_key_ref=ref))
        engine.start(name)
    engine.tick(NOW)
    engine.scheduler.shutdown(wait=True)
    assert {auth for auth, _ in Scripted.seen} == {"Bearer " + keys["key-a"], "Bearer " + keys["key-b"]}


def test_a_missing_or_unresolvable_core_key_stops_that_instance_before_anything_is_sent(core):
    engine = engine_with(lambda ctx: SyncOutcome(True, 0, None), InMemorySecretStore({"vendor": "v"}),
                         factory=lambda key: HttpCoreSink(core, key))
    engine.add_instance(InstanceConfig("one", "stub.one", {"endpoint": "e"}, {"key": "vendor"}, 60.0, core_key_ref="absent"))
    with pytest.raises(ConfigurationError):
        engine.start("one")
    status = engine.status("one")
    assert status["state"] == "FAILED" and status["last_error"]["category"] == "CONFIGURATION" and Scripted.seen == []
    no_factory = RuntimeEngine(ConnectorRegistry(), InMemorySecretStore({"vendor": "v", "k": "x" * 20}))
    no_factory.registry.register(stub_registration("stub.one"))
    no_factory.add_instance(InstanceConfig("two", "stub.one", {"endpoint": "e"}, {"key": "vendor"}, 60.0, core_key_ref="k"))
    with pytest.raises(ConfigurationError):
        no_factory.start("two")


def test_the_core_key_is_redacted_from_a_stored_error():
    key = "azk_cccccccccccc_" + "c" * 40

    def job(ctx):
        raise RuntimeError("boom " + key)
    engine = engine_with(job, InMemorySecretStore({"k": key, "vendor": "v"}), factory=lambda k: object())
    engine.add_instance(InstanceConfig("one", "stub.one", {"endpoint": "e"}, {"key": "vendor"}, 60.0, core_key_ref="k"))
    engine.start("one")
    engine.tick(NOW)
    engine.scheduler.shutdown(wait=True)
    assert key not in json.dumps(engine.status("one"), default=str)


def test_the_core_key_reference_is_validated_and_changes_the_digest_only_when_set():
    base = InstanceConfig("one", "stub.one", {"endpoint": "e"}, {"key": "vendor"})
    with_ref = InstanceConfig("one", "stub.one", {"endpoint": "e"}, {"key": "vendor"}, core_key_ref="src-key")
    assert config_digest(base) != config_digest(with_ref)
    registry = ConnectorRegistry()
    registry.register(stub_registration("stub.one"))
    from connectors.runtime import validate_instance_config
    validate_instance_config(with_ref, registry.get("stub.one"))
    with pytest.raises(ConfigurationError):
        validate_instance_config(InstanceConfig("one", "stub.one", {"endpoint": "e"}, {"key": "vendor"}, core_key_ref="../x"), registry.get("stub.one"))
