"""P7-1: the operator surface. Authenticated, internal, credential-free, and limited to the runtime's own instances."""
import json
import socket
from datetime import datetime

import pytest

from connectors.runtime import SyncOutcome, operator_api
from connectors.sdk import ErrorCategory
from tests.fixtures.runtime_stubs import failure, stub_registration
from tests.fixtures.service_support import (TOKEN, VENDOR_SECRET, call, instance_doc, make_dirs, make_service, registry_of, wait_for,
                                            write_instance)


@pytest.fixture
def svc(tmp_path):
    dirs = make_dirs(tmp_path)
    write_instance(dirs["config"], "site-a")
    write_instance(dirs["config"], "site-b")
    service = make_service(dirs, registry_of(stub_registration()))
    service.start()
    yield service
    service.shutdown()


def test_livez_is_the_only_unauthenticated_path_and_carries_no_data(svc, monkeypatch):
    monkeypatch.setattr(operator_api, "MAX_FAILURES", 1000)       # this test sends 20 wrong credentials on purpose; the limiter has its own tests
    status, body, raw = call(svc, "GET", "/livez", token=None)
    assert status == 200 and set(body) == {"status", "started_at"} and body["status"] == "ok" and "site-a" not in raw
    assert datetime.fromisoformat(body["started_at"]).tzinfo is not None   # the process start, nothing about instances or versions
    for method, path in (("GET", "/v1/instances"), ("GET", "/v1/instances/site-a"), ("POST", "/v1/instances/site-a/stop"), ("GET", "/anything")):
        for token in (None, "wrong-token-" + "x" * 30, TOKEN[:-1], TOKEN + "x", ""):
            status, body, raw = call(svc, method, path, token=token, body=b"" if method == "POST" else None)
            assert status == 401 and body["detail"]["code"] == "OPERATOR_AUTH_INVALID" and "site-a" not in raw


def test_the_service_snapshot_lists_every_instance(svc):
    status, body, _ = call(svc, "GET", "/v1/instances")
    assert status == 200 and [i["instance_id"] for i in body["instances"]] == ["site-a", "site-b"]
    assert body["service"]["phase"] == "running" and set(body) == {"generated_at", "service", "instances"}
    one = call(svc, "GET", "/v1/instances/site-a")[1]
    assert one["instance_id"] == "site-a" and one["adapter_id"] == "stub.one"


def test_unknown_instances_and_paths_are_404(svc):
    assert call(svc, "GET", "/v1/instances/nope")[0] == 404
    assert call(svc, "GET", "/v1/instances/Bad_ID")[0] == 404
    assert call(svc, "GET", "/v1/instances/site-a/extra")[0] == 404
    assert call(svc, "POST", "/v1/instances/nope/stop", body=b"")[0] == 404
    assert call(svc, "POST", "/v1/instances/site-a/delete", body=b"")[0] == 404          # no such action exists
    assert call(svc, "POST", "/v1/instances", body=b"")[0] == 404
    for method in ("PUT", "DELETE", "PATCH"):
        assert call(svc, method, "/v1/instances/site-a", body=b"")[0] == 405                 # no write verb exists on this surface
        assert call(svc, method, "/v1/instances/site-a", token=None, body=b"")[0] == 401


def test_start_stop_reset_and_test_connection(svc):
    assert call(svc, "POST", "/v1/instances/site-a/stop", body=b"")[1]["instance"]["state"] == "STOPPED"
    assert call(svc, "GET", "/v1/instances/site-b")[1]["state"] == "RUNNING"                # one instance never changes another
    assert call(svc, "POST", "/v1/instances/site-a/start", body=b"")[1]["instance"]["state"] == "RUNNING"
    tested = call(svc, "POST", "/v1/instances/site-a/test-connection", body=b"")[1]
    assert tested["result"]["ok"] is True and tested["instance"]["last_test"]["ok"] is True
    call(svc, "POST", "/v1/instances/site-a/stop", body=b"")
    assert call(svc, "POST", "/v1/instances/site-a/reset", body=b"")[1]["instance"]["state"] == "CONFIGURED"


def test_conflicts_are_409_and_connection_failures_502_without_vendor_text(tmp_path):
    dirs = make_dirs(tmp_path)
    write_instance(dirs["config"], "site-a")
    plan = [failure(ErrorCategory.AUTHENTICATION, f"bad login {VENDOR_SECRET} at vendor.example")]
    s = make_service(dirs, registry_of(stub_registration(plan=plan)))
    s.start()
    try:
        status, body, raw = call(s, "POST", "/v1/instances/site-a/start", body=b"")        # FAILED at startup: start is refused until reset
        assert status == 409 and body["detail"]["code"] == "CONFLICT"
        call(s, "POST", "/v1/instances/site-a/reset", body=b"")
        status, body, raw = call(s, "POST", "/v1/instances/site-a/start", body=b"")
        assert status == 502 and body["detail"]["code"] == "CONNECTION_TEST_FAILED"
        for text in (VENDOR_SECRET, "vendor.example", "bad login"):
            assert text not in raw
        assert call(s, "POST", "/v1/instances/site-a/reset", body=b"")[1]["instance"]["state"] == "CONFIGURED"
    finally:
        s.shutdown()


def test_resetting_a_running_instance_is_a_conflict(svc):
    status, body, _ = call(svc, "POST", "/v1/instances/site-a/reset", body=b"")
    assert status == 409 and body["detail"]["code"] == "CONFLICT"


def test_a_request_body_is_not_expected_and_a_large_one_is_refused(svc):
    assert call(svc, "POST", "/v1/instances/site-a/test-connection", body=b"{}")[0] == 200
    assert call(svc, "POST", "/v1/instances/site-a/test-connection", body=b"x" * 5000)[0] == 413


def test_the_snapshot_never_carries_credentials_hosts_point_ids_or_raw_error_messages(tmp_path):
    dirs = make_dirs(tmp_path)
    write_instance(dirs["config"], "site-a", instance_doc("site-a", settings={"endpoint": "https://secret-host.vendor.example/api"}))

    def boom(ctx):
        raise RuntimeError(f"cannot reach secret-host.vendor.example point=AHU-7/Temp token={VENDOR_SECRET}")
    s = make_service(dirs, registry_of(stub_registration(sync=boom)))
    s.start()
    try:
        wait_for(lambda: s.instance_snapshot("site-a")["last_error"])
        status, body, raw = call(s, "GET", "/v1/instances")
        assert status == 200 and set(body["instances"][0]["last_error"]) == {"category", "at"}
        everything = raw + call(s, "GET", "/v1/instances/site-a")[2]
        for text in (VENDOR_SECRET, "secret-host", "vendor.example", "AHU-7", "cannot reach", "stub-key", "endpoint", "https://"):
            assert text not in everything, text
        assert s.engine.status("site-a")["last_error"]["message"]        # the lifecycle keeps its (redacted) message; the surface does not expose it
    finally:
        s.shutdown()


def test_the_surface_binds_to_loopback_by_default_and_a_port_in_use_is_an_error(tmp_path):
    dirs = make_dirs(tmp_path)
    blocker = socket.socket()
    blocker.bind(("127.0.0.1", 0))
    blocker.listen(1)
    try:
        s = make_service(dirs, registry_of(stub_registration()), port=blocker.getsockname()[1])
        with pytest.raises(OSError):
            s.start()
        ok = make_service(dirs, registry_of(stub_registration()))        # the failed start released the state lock
        ok.start()
        assert ok._operator._httpd.server_address[0] == "127.0.0.1"
        ok.shutdown()
    finally:
        blocker.close()


def test_operator_actions_are_written_to_the_state_file_immediately(tmp_path):
    dirs = make_dirs(tmp_path)
    write_instance(dirs["config"], "site-a")
    s = make_service(dirs, registry_of(stub_registration()), save_seconds=3600)       # the background saver is effectively off
    s.start()
    try:
        call(s, "POST", "/v1/instances/site-a/stop", body=b"")
        saved = json.load(open(dirs["state"] + "/state.json"))
        assert "site-a" in saved["instances"]
    finally:
        s.shutdown()
