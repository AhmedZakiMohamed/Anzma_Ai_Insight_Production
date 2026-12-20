"""P7-1: the runtime service with stub adapters. Startup, isolation of bad instances, persisted state, one runtime per site, shutdown."""
import json
import logging
import os
import threading

import pytest

from connectors.runtime import ConfigurationError, InMemorySecretStore, SyncOutcome
from connectors.runtime.service import RuntimeService, ServiceConfig, ServiceConfigError, create_service
from connectors.runtime.state_store import StateDirectoryBusy
from connectors.sdk import ErrorCategory
from tests.fixtures.runtime_stubs import failure, stub_registration
from tests.fixtures.service_support import (CORE_KEY, TOKEN, VENDOR_SECRET, call, instance_doc, make_dirs, make_service, registry_of,
                                            wait_for, write_instance, write_secret)


@pytest.fixture
def dirs(tmp_path):
    return make_dirs(tmp_path)


@pytest.fixture
def running():
    started = []

    def _start(service):
        service.start()
        started.append(service)
        return service
    yield _start
    for s in started:
        s.shutdown()


def state_of(service, instance_id):
    return service.instance_snapshot(instance_id)["state"]


# ------------------------------------------------------------------------------------------------------------ startup
def test_valid_instances_start_run_on_schedule_and_report_through_the_snapshot(dirs, running):
    ran = []
    reg = registry_of(stub_registration(sync=lambda ctx: (ran.append(ctx.instance_id), SyncOutcome(True, 1, "ok"))[1]))
    for name in ("site-a", "site-b"):
        write_instance(dirs["config"], name, instance_doc(name, interval_seconds=1))
    s = running(make_service(dirs, reg))
    snap = s.snapshot()
    assert snap["service"]["phase"] == "running" and snap["service"]["instances_loaded"] == 2 and snap["service"]["config_errors"] == []
    assert [i["instance_id"] for i in snap["instances"]] == ["site-a", "site-b"]
    wait_for(lambda: {"site-a", "site-b"} <= set(ran))
    wait_for(lambda: all(i["runs"] >= 1 and i["state"] == "RUNNING" for i in s.snapshot()["instances"]))


def test_an_invalid_file_or_unstartable_instance_never_stops_the_others(dirs, running):
    built = []
    reg = registry_of(stub_registration(built=built))
    write_instance(dirs["config"], "good")
    with open(os.path.join(dirs["config"], "bad.json"), "w") as handle:
        handle.write("{nope")
    write_instance(dirs["config"], "no-secret", instance_doc("no-secret", secret_refs={"key": "does-not-exist"}))
    s = running(make_service(dirs, reg))
    snap = s.snapshot()
    assert state_of(s, "good") == "RUNNING"
    assert state_of(s, "no-secret") == "FAILED" and s.instance_snapshot("no-secret")["last_error"]["category"] == "CONFIGURATION"
    assert [e["file"] for e in snap["service"]["config_errors"]] == ["bad.json"]


def test_an_empty_configuration_directory_runs_with_nothing_to_do(dirs, running):
    s = running(make_service(dirs, registry_of(stub_registration())))
    assert s.snapshot()["instances"] == [] and s.snapshot()["service"]["phase"] == "running"


def test_a_missing_configuration_directory_stops_startup_and_releases_the_state_lock(dirs):
    os.rmdir(dirs["config"])
    s = make_service(dirs, registry_of(stub_registration()))
    with pytest.raises(ConfigurationError):
        s.start()
    again = make_service(dirs, registry_of(stub_registration()))
    os.makedirs(dirs["config"])
    again.start()
    again.shutdown()


def test_the_operator_token_must_be_long_ascii(dirs):
    for bad in ("short", "é" * 40, None, 5):
        with pytest.raises(ServiceConfigError):
            RuntimeService(dirs["config"], dirs["state"], registry_of(stub_registration()), InMemorySecretStore(), None, operator_token=bad)


# ----------------------------------------------------------------------------------- an unapproved site mapping starts nothing
def test_an_unapproved_site_mapping_stops_the_instance_before_any_source_is_contacted(dirs, running):
    from connectors.mqtt.registration import registration as mq
    from tests.unit.test_mqtt_runtime_flow import AHU, mapping_doc
    path = os.path.join(dirs["config"], "map.json")
    with open(path, "w") as handle:
        json.dump(mapping_doc("mq-1", AHU, approved=False), handle)
    write_secret(dirs["secrets"], "mq-pass", "mq-password-123")
    write_instance(dirs["config"], "mq-1", instance_doc(
        "mq-1", "anzma.mqtt", {"broker": "127.0.0.1:1", "username": "u", "tls": False, "allow_cleartext": True, "mapping_path": path},
        {"password": "mq-pass"}))
    sent = []
    sink = type("Sink", (), {"submit": lambda self, b: sent.append(b)})()
    s = running(make_service(dirs, registry_of(mq()), sink=sink))
    assert state_of(s, "mq-1") == "FAILED" and s.instance_snapshot("mq-1")["last_error"]["category"] == "CONFIGURATION"
    assert s.instance_snapshot("mq-1")["runs"] == 0 and sent == []


# ----------------------------------------------------------------------------------------------- persisted state (D2)
def test_an_open_circuit_survives_a_restart_without_contacting_the_source_again(dirs):
    built, plan = [], [failure(ErrorCategory.AUTHENTICATION)]
    reg = registry_of(stub_registration(plan=plan, built=built))
    write_instance(dirs["config"], "site-a")
    first = make_service(dirs, reg)
    first.start()
    assert state_of(first, "site-a") == "FAILED" and built[0].calls == 1          # one login attempt, rejected: the circuit opens
    assert first.shutdown() is True
    built.clear()
    second = make_service(dirs, reg)
    second.start()
    try:
        assert state_of(second, "site-a") == "FAILED" and built == []              # no connector was even built: no further login attempt
        status = second.instance_snapshot("site-a")
        assert status["last_error"]["category"] == "AUTHENTICATION" and status["consecutive_failures"] == 1
        plan.clear()                                                                 # the operator fixed the password at the source
        assert second.action("site-a", "reset")["instance"]["state"] == "CONFIGURED"
        assert second.action("site-a", "start")["instance"]["state"] == "RUNNING"   # the operator override works
    finally:
        second.shutdown()


def test_a_changed_configuration_discards_the_saved_state(dirs):
    built, plan = [], [failure(ErrorCategory.AUTHENTICATION)]
    reg = registry_of(stub_registration(plan=plan, built=built))
    write_instance(dirs["config"], "site-a")
    first = make_service(dirs, reg)
    first.start()
    first.shutdown()
    plan.clear()
    write_instance(dirs["config"], "site-a", instance_doc("site-a", interval_seconds=77))     # the operator changed the configuration
    built.clear()
    second = make_service(dirs, reg)
    second.start()
    try:
        assert state_of(second, "site-a") == "RUNNING" and len(built) == 1 and second.instance_snapshot("site-a")["last_error"] is None
    finally:
        second.shutdown()


def test_corrupt_state_is_a_clean_start_with_a_prominent_warning(dirs, caplog):
    with open(os.path.join(dirs["state"], "state.json"), "w") as handle:
        handle.write("{broken")
    write_instance(dirs["config"], "site-a")
    s = make_service(dirs, registry_of(stub_registration()))
    with caplog.at_level(logging.WARNING, logger="anzma.connectors.runtime"):
        s.start()
    try:
        assert state_of(s, "site-a") == "RUNNING"
        assert s.snapshot()["service"]["state_warning"].startswith("STATE FILE CORRUPT")
        assert any("STATE FILE CORRUPT" in r.getMessage() and r.levelno == logging.WARNING for r in caplog.records)
        assert os.path.exists(os.path.join(dirs["state"], "state.json.corrupt"))
    finally:
        s.shutdown()


def test_the_state_file_holds_no_secret_payload_or_error_text(dirs):
    reg = registry_of(stub_registration(plan=[failure(ErrorCategory.AUTHENTICATION, f"login failed password={VENDOR_SECRET} host vendor.example")]))
    write_instance(dirs["config"], "site-a")
    s = make_service(dirs, reg)
    s.start()
    s.shutdown()
    text = open(os.path.join(dirs["state"], "state.json")).read()
    entry = json.loads(text)["instances"]["site-a"]
    assert set(entry) == {"config_digest", "circuit_open", "consecutive_failures", "last_success_at", "last_error_category"}
    assert entry["circuit_open"] is True and entry["last_error_category"] == "AUTHENTICATION"
    for forbidden in (VENDOR_SECRET, "vendor.example", "login failed", "stub-key"):
        assert forbidden not in text


def test_state_changes_are_written_without_waiting_for_shutdown(dirs, running):
    write_instance(dirs["config"], "site-a")
    s = running(make_service(dirs, registry_of(stub_registration(sync=lambda ctx: SyncOutcome(True, 0, None)))))
    path = os.path.join(dirs["state"], "state.json")
    wait_for(lambda: os.path.exists(path) and json.load(open(path))["instances"]["site-a"]["last_success_at"])


def test_only_one_runtime_may_use_a_state_directory(dirs, running):
    reg = registry_of(stub_registration())
    write_instance(dirs["config"], "site-a")
    running(make_service(dirs, reg))
    other = make_service(dirs, reg)
    with pytest.raises(StateDirectoryBusy):
        other.start()


def test_state_is_restored_into_fresh_instances_only(dirs):
    from connectors.runtime.lifecycle import Instance
    from connectors.runtime.config import InstanceConfig
    reg = registry_of(stub_registration())
    inst = Instance(InstanceConfig("a", "stub.one", {"endpoint": "e"}, {"key": "stub-key"}), reg.get("stub.one"), InMemorySecretStore({"stub-key": "v"}))
    inst.initialize()
    with pytest.raises(RuntimeError):
        inst.restore(circuit_open=True, consecutive_failures=1, last_success_at=None, last_error_category="CONNECTION")


# ---------------------------------------------------------------------------------------------------------- shutdown
def test_graceful_shutdown_stops_everything_persists_and_releases(dirs):
    write_instance(dirs["config"], "site-a")
    s = make_service(dirs, registry_of(stub_registration()))
    s.start()
    port = s.operator_port
    assert s.shutdown() is True and s.snapshot()["service"]["phase"] == "stopped"
    assert state_of(s, "site-a") == "STOPPED"
    with pytest.raises(OSError):
        import urllib.request
        urllib.request.urlopen(f"http://127.0.0.1:{port}/livez", timeout=2)
    again = make_service(dirs, registry_of(stub_registration()))
    again.start()                      # the state lock is free again
    again.shutdown()
    assert s.shutdown() is True        # idempotent


def test_a_run_that_will_not_wind_down_is_reported_within_the_budget(dirs):
    release, entered = threading.Event(), threading.Event()

    def hung(ctx):
        entered.set()
        release.wait(20)                # ignores ctx.cancelled(): a misbehaving job
        return SyncOutcome(True, 0, None)
    write_instance(dirs["config"], "site-a")
    s = make_service(dirs, registry_of(stub_registration(sync=hung)), shutdown_seconds=0.5)
    s.start()
    try:
        assert entered.wait(5)
        import time
        t0 = time.monotonic()
        assert s.shutdown() is False and time.monotonic() - t0 < 4
        assert state_of(s, "site-a") == "STOPPED"
    finally:
        release.set()


def test_a_cooperative_run_winds_down_cleanly(dirs):
    entered = threading.Event()

    def polite(ctx):
        entered.set()
        for _ in range(400):
            if ctx.cancelled():
                break
            threading.Event().wait(0.01)
        return SyncOutcome(False, 0, "cancelled")
    write_instance(dirs["config"], "site-a")
    s = make_service(dirs, registry_of(stub_registration(sync=polite)), shutdown_seconds=5)
    s.start()
    assert entered.wait(5) and s.shutdown() is True


# -------------------------------------------------------------------------------- service environment and secret wiring
ENV = {"ANZMA_RUNTIME_CONFIG_DIR": "/c", "ANZMA_RUNTIME_STATE_DIR": "/s", "ANZMA_CORE_URL": "http://127.0.0.1:1", "ANZMA_SECRETS_DIR": "/x"}


def test_environment_defaults_and_validation():
    c = ServiceConfig.from_env(ENV)
    assert (c.secrets_mode, c.bind, c.port, c.max_workers, c.shutdown_seconds, c.core_key_ref, c.operator_token_ref) == (
        "files", "127.0.0.1", 18113, 4, 30.0, "core_api_key", "operator_token")
    bad = [{k: v for k, v in ENV.items() if k != "ANZMA_CORE_URL"}, {**ENV, "ANZMA_SECRETS_MODE": "vault"},
           {k: v for k, v in ENV.items() if k != "ANZMA_SECRETS_DIR"}, {**ENV, "ANZMA_RUNTIME_PORT": "x"}, {**ENV, "ANZMA_RUNTIME_PORT": "70000"},
           {**ENV, "ANZMA_RUNTIME_MAX_WORKERS": "0"}, {**ENV, "ANZMA_RUNTIME_SHUTDOWN_SECONDS": "0"}]
    for env in bad:
        with pytest.raises(ServiceConfigError):
            ServiceConfig.from_env(env)
    assert ServiceConfig.from_env({**ENV, "ANZMA_SECRETS_MODE": "env", "ANZMA_SECRETS_DIR": ""}).secrets_mode == "env"


def test_the_core_key_and_the_operator_token_resolve_through_the_same_secret_store(dirs):
    resolved = []

    class Recording(InMemorySecretStore):
        def resolve(self, reference):
            resolved.append(reference)
            return super().resolve(reference)
    store = Recording({"core_api_key": CORE_KEY, "operator_token": TOKEN, "custom-ref": TOKEN})
    cfg = ServiceConfig.from_env({**ENV, "ANZMA_RUNTIME_CONFIG_DIR": dirs["config"], "ANZMA_RUNTIME_STATE_DIR": dirs["state"],
                                  "ANZMA_RUNTIME_PORT": "0", "ANZMA_OPERATOR_TOKEN_REF": "custom-ref"})
    service = create_service(cfg, registry_of(stub_registration()), store)
    assert resolved == ["core_api_key", "custom-ref", "discovery_token"] and CORE_KEY not in repr(service.engine._sink)


def test_an_unresolvable_operator_token_refuses_to_start_without_naming_a_value(dirs):
    cfg = ServiceConfig.from_env({**ENV, "ANZMA_RUNTIME_CONFIG_DIR": dirs["config"], "ANZMA_RUNTIME_STATE_DIR": dirs["state"]})
    with pytest.raises(ServiceConfigError) as caught:
        create_service(cfg, registry_of(stub_registration()), InMemorySecretStore({"core_api_key": CORE_KEY}))
    assert "operator token" in str(caught.value) and CORE_KEY not in str(caught.value)


def test_the_default_core_key_is_optional_because_instances_may_bring_their_own(dirs):
    cfg = ServiceConfig.from_env({**ENV, "ANZMA_RUNTIME_CONFIG_DIR": dirs["config"], "ANZMA_RUNTIME_STATE_DIR": dirs["state"]})
    service = create_service(cfg, registry_of(stub_registration()), InMemorySecretStore({"operator_token": TOKEN}))
    assert service.engine._sink is None and service.engine._sink_factory is not None


def test_an_invalid_core_url_refuses_to_start_even_without_a_default_key(dirs):
    cfg = ServiceConfig.from_env({**ENV, "ANZMA_CORE_URL": "http://core.example.com", "ANZMA_RUNTIME_CONFIG_DIR": dirs["config"],
                                  "ANZMA_RUNTIME_STATE_DIR": dirs["state"]})
    with pytest.raises(ServiceConfigError, match="HTTPS"):
        create_service(cfg, registry_of(stub_registration()), InMemorySecretStore({"operator_token": TOKEN}))
    allowed = ServiceConfig.from_env({**ENV, "ANZMA_CORE_URL": "http://core:8000", "ANZMA_CORE_ALLOW_HTTP_HOSTS": "core",
                                      "ANZMA_RUNTIME_CONFIG_DIR": dirs["config"], "ANZMA_RUNTIME_STATE_DIR": dirs["state"]})
    create_service(allowed, registry_of(stub_registration()), InMemorySecretStore({"operator_token": TOKEN}))


def test_rotation_needs_stop_reset_start_because_a_stop_alone_keeps_the_built_connector(dirs, running):
    built = []
    write_instance(dirs["config"], "site-a")
    s = running(make_service(dirs, registry_of(stub_registration(built=built))))
    assert built[0]._secrets == {"key": VENDOR_SECRET}
    write_secret(dirs["secrets"], "stub-key", "rotated-value")
    s.action("site-a", "stop")
    s.action("site-a", "start")
    assert len(built) == 1 and built[0]._secrets == {"key": VENDOR_SECRET}              # a stop alone does not re-read the secret
    s.action("site-a", "stop")
    s.action("site-a", "reset")
    s.action("site-a", "start")
    assert len(built) == 2 and built[1]._secrets == {"key": "rotated-value"}
