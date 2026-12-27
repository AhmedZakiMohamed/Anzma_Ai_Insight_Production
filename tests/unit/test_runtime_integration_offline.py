"""Phase 4 integration, fully offline: real Reference REST server and a fake Core, both on loopback; EBO behind a stub client.

Covers the whole path Adapters -> runtime -> Core API: registration, configuration with secret references, lifecycle, scheduled
sync with the adapter's durable checkpoint, retries, and independence of instances. No Docker, no database, no live EBO, no real Core.
"""
import json
import os
import threading
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import pytest

from connectors.ebo_ews.registration import registration as ebo_registration
from connectors.reference_rest import server
from connectors.reference_rest.registration import registration as rest_registration
from connectors.runtime import (ConnectorRegistry, HttpCoreSink, InMemorySecretStore, InstanceConfig, RuntimeEngine)
from tests.fixtures.runtime_stubs import T0
from tests.unit.test_ebo_ews import FakeEws

CORE_KEY, SRC_TOKEN = "core-key-0123456789", "src-token-0123456789"
LOOKBACK = 60 * 86400   # reaches the November fixture events from the fixed test clock


class FakeCore(BaseHTTPRequestHandler):
    batches: list = []
    mode = "ok"
    auth: list = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).auth.append(self.headers.get("Authorization"))
        if self.path != "/api/v1/ingest/batches":
            return self._send(404, {})
        if type(self).mode == "unauthorized":
            return self._send(401, {})
        if type(self).mode == "down":
            return self._send(503, {})
        type(self).batches.append(body)
        if type(self).mode in ("unlinked", "mixed"):          # what Core answers when nothing is linked yet: HTTP 422
            return self._send(422, refused(body, "ASSET_UNRESOLVED", last="UNIT_MISMATCH" if type(self).mode == "mixed" else None))
        rejected = 1 if type(self).mode == "reject" else 0
        self._send(200, {"batch_id": body["batch_id"], "status": "ACCEPTED",
                         "counts": {"received": len(body["records"]), "accepted": len(body["records"]) - rejected, "rejected": rejected}})

    def _send(self, status, doc):
        raw = json.dumps(doc).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *a):
        pass


def refused(body, reason, last=None):
    """Core's answer when it refuses every record of a batch (status REJECTED, committed)."""
    codes = [reason] * len(body["records"])
    if last:
        codes[-1] = last
    return {"batch_id": body["batch_id"], "status": "REJECTED", "transaction": "COMMITTED",
            "counts": {"received": len(codes), "accepted": 0, "duplicate": 0, "rejected": len(codes)},
            "results": [{"index": i, "record_type": "event", "outcome": "REJECTED", "reason_code": c} for i, c in enumerate(codes)]}


def serve(handler):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, f"http://127.0.0.1:{httpd.server_port}"


@pytest.fixture
def world(tmp_path):
    FakeCore.batches, FakeCore.mode, FakeCore.auth = [], "ok", []
    with patch.dict(os.environ, {"REFERENCE_API_TOKEN": SRC_TOKEN}):
        src, src_url = serve(server.Handler)
        core, core_url = serve(FakeCore)
        registry = ConnectorRegistry()
        registry.register(rest_registration())
        registry.register(ebo_registration(client_factory=lambda config: FakeEws()))
        secrets = InMemorySecretStore({"src-a": SRC_TOKEN, "src-b": SRC_TOKEN, "src-bad": "wrong", "ebo-pw": "p"})
        engine = RuntimeEngine(registry, secrets, HttpCoreSink(core_url, CORE_KEY), clock=lambda: T0)

        def rest(instance_id, source, ref="src-a", interval=3600.0, **extra):
            settings = {"base_url": src_url, "source_code": source, "building_code": "MAIN-TOWER", "lookback_seconds": LOOKBACK,
                        "state_path": str(tmp_path / f"{instance_id}.sqlite3"), **extra}
            return engine.add_instance(InstanceConfig(instance_id, "anzma.reference-rest", settings, {"token": ref}, interval))
        engine.rest, engine.tmp = rest, tmp_path
        yield engine
        engine.shutdown()
        for httpd in (src, core):
            httpd.shutdown()
            httpd.server_close()


def run(engine, now):
    return [f.result(timeout=20) for f in engine.tick(now)]


def test_rest_instance_syncs_history_to_core_with_the_core_key_and_contract_1_0(world):
    world.rest("rest-a", "src-a")
    world.start("rest-a")
    assert run(world, T0) == [{"ok": True, "complete": True, "detail": "COMPLETE"}]
    assert len(FakeCore.batches) == 1 and len(FakeCore.batches[0]["records"]) == 11
    assert FakeCore.batches[0]["contract_version"] == "1.0" and FakeCore.batches[0]["source"]["source_code"] == "src-a"
    assert set(FakeCore.auth) == {"Bearer " + CORE_KEY}
    assert world.status("rest-a")["last_success_at"]


def test_second_run_continues_after_the_checkpoint_and_does_not_resend_history(world):
    world.rest("rest-a", "src-a", interval=60)
    world.start("rest-a")
    run(world, T0)
    run(world, T0 + timedelta(seconds=60))
    assert len(FakeCore.batches) == 2 and FakeCore.batches[1]["records"] == []          # window moved on: nothing new, no resend


def test_two_rest_instances_and_an_ebo_instance_run_independently_in_one_runtime(world):
    world.rest("rest-a", "src-a")
    world.rest("rest-b", "src-b", ref="src-b")
    world.add_instance(InstanceConfig("ebo-1", "anzma.ebo-ews", {"base_url": "https://ebo.example", "user": "u"},
                                      {"password": "ebo-pw"}, 3600.0))
    for i in ("rest-a", "rest-b", "ebo-1"):
        world.start(i)
    results = run(world, T0)
    assert len(results) == 3 and all(r["ok"] for r in results)
    assert {b["source"]["source_code"] for b in FakeCore.batches} == {"src-a", "src-b"}   # EBO sent nothing: it is monitored only
    modes = {s["instance_id"]: s["mode"] for s in world.statuses()}
    assert modes == {"rest-a": "sync", "rest-b": "sync", "ebo-1": "health"}


def test_bad_source_credential_fails_one_instance_without_touching_the_others(world):
    world.rest("rest-good", "src-a")
    world.rest("rest-bad", "src-b", ref="src-bad")
    world.start("rest-good")
    with pytest.raises(ConnectionError):                      # the start-time connection test rejects the credential
        world.start("rest-bad")
    bad = world.status("rest-bad")
    # KNOWN LIMIT (adapter, unchanged): ReferenceRESTConnector.test_connection reports every failure, a 401 included, as
    # CONNECTION_FAILED, so the runtime sees a retryable CONNECTION failure here, not AUTHENTICATION. It is still never RUNNING.
    assert bad["state"] in ("STOPPED", "FAILED") and bad["last_error"]["category"] == "CONNECTION"
    assert all(r["ok"] for r in run(world, T0)) and world.status("rest-good")["state"] == "RUNNING"
    assert "wrong" not in repr(world.statuses())


def test_core_unavailable_is_retried_with_backoff_and_resends_the_same_batch(world):
    world.rest("rest-a", "src-a", interval=3600)
    world.start("rest-a")
    FakeCore.mode = "down"
    assert run(world, T0)[0]["ok"] is False
    assert world.status("rest-a")["state"] == "RUNNING" and world.status("rest-a")["last_error"]["category"] == "CONNECTION"
    FakeCore.mode = "ok"
    assert run(world, T0 + timedelta(seconds=1))[0]["ok"] is True      # resumes the interrupted range; nothing was lost or doubled
    assert len(FakeCore.batches) == 1 and len(FakeCore.batches[0]["records"]) == 11


def test_core_rejecting_records_opens_the_circuit_and_is_not_retried(world):
    world.rest("rest-a", "src-a")
    world.start("rest-a")
    FakeCore.mode = "reject"
    run(world, T0)
    s = world.status("rest-a")
    assert s["state"] == "FAILED" and s["last_error"]["category"] == "CORE_REJECTED"
    assert run(world, T0 + timedelta(days=1)) == []


def test_records_for_devices_not_linked_yet_do_not_fail_the_instance_so_discovery_can_run(world):
    world.rest("rest-a", "src-a", interval=60)
    world.start("rest-a")
    FakeCore.mode = "unlinked"
    assert run(world, T0)[0]["ok"] is True                              # the cursor moved: Core keeps the refused records
    s = world.status("rest-a")
    assert s["state"] == "RUNNING" and s["last_error"] is None
    run(world, T0 + timedelta(seconds=60))
    assert len(FakeCore.batches) == 2 and FakeCore.batches[1]["records"] == []      # not the same batch again


def test_an_unlinked_refusal_mixed_with_any_other_reason_still_opens_the_circuit(world):
    world.rest("rest-a", "src-a")
    world.start("rest-a")
    FakeCore.mode = "mixed"
    run(world, T0)
    s = world.status("rest-a")
    assert s["state"] == "FAILED" and s["last_error"]["category"] == "CORE_REJECTED"


def test_core_credential_rejected_is_an_authentication_failure_and_the_key_is_never_stored(world):
    world.rest("rest-a", "src-a")
    world.start("rest-a")
    FakeCore.mode = "unauthorized"
    run(world, T0)
    s = world.status("rest-a")
    assert s["state"] == "FAILED" and s["last_error"]["category"] == "AUTHENTICATION"
    assert CORE_KEY not in json.dumps(s) and SRC_TOKEN not in json.dumps(s)


def test_restart_resumes_from_the_durable_checkpoint(world):
    world.rest("rest-a", "src-a")
    world.start("rest-a")
    run(world, T0)
    world.stop("rest-a")
    world.remove_instance("rest-a")
    world.rest("rest-a", "src-a")                              # a new process would do exactly this: same state file
    world.start("rest-a")
    run(world, T0 + timedelta(seconds=30))
    assert len(FakeCore.batches[0]["records"]) == 11 and FakeCore.batches[1]["records"] == []


def test_ebo_instance_is_monitored_through_the_runtime_with_no_write_operation(world):
    stub = FakeEws()
    reg = ebo_registration(client_factory=lambda config: stub)
    engine = RuntimeEngine(ConnectorRegistry(), InMemorySecretStore({"p": "pw"}), clock=lambda: T0)
    engine.registry.register(reg)
    engine.add_instance(InstanceConfig("ebo-1", "anzma.ebo-ews", {"base_url": "https://ebo.example", "user": "u"}, {"password": "p"}))
    assert engine.test_connection("ebo-1")["ok"]
    engine.start("ebo-1")
    assert [f.result(5)["ok"] for f in engine.tick(T0)] == [True]
    assert {name for name, *_ in stub.calls} == {"GetWebServiceInformation"}       # only the read-only information call
    engine.shutdown()


def test_ebo_authentication_failure_trips_the_circuit_without_retrying():
    from connectors.ebo_ews.client import AuthenticationFailed

    class Rejecting(FakeEws):
        def get_web_service_information(self):
            self.calls.append(("GetWebServiceInformation", (), None))
            raise AuthenticationFailed("rejected")
    stub = Rejecting()
    engine = RuntimeEngine(ConnectorRegistry(), InMemorySecretStore({"p": "pw"}), clock=lambda: T0)
    engine.registry.register(ebo_registration(client_factory=lambda config: stub))
    engine.add_instance(InstanceConfig("ebo-1", "anzma.ebo-ews", {"base_url": "https://ebo.example", "user": "u"}, {"password": "p"}))
    with pytest.raises(ConnectionError):
        engine.start("ebo-1")
    assert engine.status("ebo-1")["state"] == "FAILED" and len(stub.calls) == 1
    engine.shutdown()
