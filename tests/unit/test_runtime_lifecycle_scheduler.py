"""Phase 4: lifecycle, failure handling, scheduling and the generic runner, with stub adapters (no network, no Core)."""
import threading
from datetime import timedelta

import pytest

from connectors.runtime import (ConfigurationError, ConnectorRegistry, InMemorySecretStore, InstanceConfig, RuntimeEngine,
                                State, SyncOutcome)
from connectors.sdk import ErrorCategory
from tests.fixtures.runtime_stubs import T0, failure, stub_registration

SECRETS = InMemorySecretStore({"ref1": "s3cret-one", "ref2": "s3cret-two"})


def make_engine(*registrations, sink=None):
    reg = ConnectorRegistry()
    for r in registrations:
        reg.register(r)
    return RuntimeEngine(reg, SECRETS, sink, clock=lambda: T0)


def cfg(instance_id="i-1", adapter="stub.one", ref="ref1", interval=60.0, **kw):
    return InstanceConfig(instance_id, adapter, {"endpoint": "http://x"}, {"key": ref}, interval_seconds=interval, **kw)


def drain(futures):
    return [f.result(timeout=5) for f in futures]


# ---- lifecycle
def test_standard_lifecycle_configure_initialize_test_start_health_stop():
    built = []
    engine = make_engine(stub_registration(built=built))
    engine.add_instance(cfg())
    assert engine.status("i-1")["state"] == "CONFIGURED" and not built       # nothing built, no secret resolved yet
    assert engine.test_connection("i-1")["ok"] and engine.status("i-1")["state"] == "INITIALIZED"
    engine.start("i-1")
    assert engine.status("i-1")["state"] == "RUNNING" and engine.health("i-1")["status"] == "CONNECTED"
    assert engine.stop("i-1") is True
    assert engine.status("i-1")["state"] == "STOPPED" and built[0].closed
    engine.start("i-1")                                                       # restartable after stop
    assert engine.status("i-1")["state"] == "RUNNING"


def test_start_with_a_failing_connection_test_never_runs():
    engine = make_engine(stub_registration(plan=[failure(ErrorCategory.AUTHENTICATION)]))
    engine.add_instance(cfg())
    with pytest.raises(ConnectionError):
        engine.start("i-1")
    assert engine.status("i-1")["state"] != "RUNNING"


def test_build_failure_marks_instance_failed_and_reset_recovers():
    def boom(settings, secrets):
        raise RuntimeError("cannot connect with s3cret-one")
    reg = stub_registration()
    reg = type(reg)(reg.manifest, reg.descriptor, boom, None, reg.optional_settings)
    engine = make_engine(reg)
    engine.add_instance(cfg())
    with pytest.raises(ConfigurationError):
        engine.start("i-1")
    status = engine.status("i-1")
    assert status["state"] == "FAILED" and status["last_error"]["category"] == "CONFIGURATION"
    assert "s3cret-one" not in repr(status)                                   # redacted
    with pytest.raises(RuntimeError):
        engine.start("i-1")                                                   # circuit open until reset
    engine.reset("i-1")
    assert engine.status("i-1")["state"] == "CONFIGURED"


def test_unresolvable_secret_fails_closed():
    engine = make_engine(stub_registration())
    engine.add_instance(cfg(ref="missing"))
    with pytest.raises(ConfigurationError):
        engine.start("i-1")
    assert engine.status("i-1")["state"] == "FAILED"


def test_a_connector_missing_the_lifecycle_protocol_is_refused():
    reg = stub_registration()
    reg = type(reg)(reg.manifest, reg.descriptor, lambda s, k: object(), None, reg.optional_settings)
    engine = make_engine(reg)
    engine.add_instance(cfg())
    with pytest.raises(ConfigurationError):
        engine.start("i-1")


def test_duplicate_instance_and_unknown_adapter_are_refused():
    engine = make_engine(stub_registration())
    engine.add_instance(cfg())
    with pytest.raises(ConfigurationError):
        engine.add_instance(cfg())
    with pytest.raises(Exception):
        engine.add_instance(cfg("i-2", adapter="not.registered"))


# ---- scheduling
def test_interval_scheduling_runs_when_due_and_not_before():
    engine = make_engine(stub_registration())
    engine.add_instance(cfg(interval=60))
    engine.start("i-1")
    assert drain(engine.tick(T0))[0]["ok"]                       # first run is immediate
    assert engine.tick(T0 + timedelta(seconds=59)) == []         # not due
    assert len(drain(engine.tick(T0 + timedelta(seconds=60)))) == 1
    assert engine.status("i-1")["runs"] == 2


def test_per_instance_intervals_are_independent():
    engine = make_engine(stub_registration())
    engine.add_instance(cfg("fast", interval=10))
    engine.add_instance(cfg("slow", ref="ref2", interval=100))
    engine.start("fast"), engine.start("slow")
    drain(engine.tick(T0))
    drain(engine.tick(T0 + timedelta(seconds=10)))
    drain(engine.tick(T0 + timedelta(seconds=20)))
    assert engine.status("fast")["runs"] == 3 and engine.status("slow")["runs"] == 1


def test_stopped_and_unstarted_instances_are_never_scheduled():
    engine = make_engine(stub_registration())
    engine.add_instance(cfg("a")), engine.add_instance(cfg("b", ref="ref2"))
    engine.start("a")
    engine.stop("a")
    assert engine.tick(T0) == []


def test_overlapping_runs_are_prevented():
    gate, entered, runs = threading.Event(), threading.Event(), []

    def slow(ctx):
        runs.append(ctx.now)
        entered.set()
        gate.wait(5)
        return SyncOutcome(True, 0)
    engine = make_engine(stub_registration(sync=slow))
    engine.add_instance(cfg(interval=1))
    engine.start("i-1")
    first = engine.tick(T0)
    assert entered.wait(5) and len(first) == 1
    assert engine.tick(T0 + timedelta(seconds=30)) == []         # due again, but the first run is still in flight
    assert engine.status("i-1")["skipped_overlaps"] >= 1 and engine.status("i-1")["running_now"]
    gate.set()
    drain(first)
    assert len(runs) == 1
    assert len(drain(engine.tick(T0 + timedelta(seconds=40)))) == 1  # free again


def test_stop_waits_for_the_running_job_and_signals_cancellation():
    entered, seen = threading.Event(), []

    def job(ctx):
        entered.set()
        for _ in range(500):
            if ctx.cancelled():
                seen.append("cancelled")
                break
            threading.Event().wait(0.01)
        return SyncOutcome(True, 0)
    engine = make_engine(stub_registration(sync=job))
    engine.add_instance(cfg())
    engine.start("i-1")
    futures = engine.tick(T0)
    assert entered.wait(5)
    assert engine.stop("i-1") is True and seen == ["cancelled"]
    drain(futures)


# ---- failure handling
def test_retryable_failure_backs_off_then_recovers():
    calls = iter([failure(ErrorCategory.TIMEOUT), failure(ErrorCategory.CONNECTION), None])

    def job(ctx):
        step = next(calls)
        if step:
            raise step
        return SyncOutcome(True, 1)
    engine = make_engine(stub_registration(sync=job))
    engine.add_instance(cfg(interval=600))
    engine.start("i-1")
    assert drain(engine.tick(T0))[0]["ok"] is False
    s = engine.status("i-1")
    assert s["state"] == "RUNNING" and s["consecutive_failures"] == 1 and s["last_error"]["category"] == "TIMEOUT"
    assert engine.tick(T0 + timedelta(seconds=0.5)) == []                    # backoff 1 s, not yet
    assert not drain(engine.tick(T0 + timedelta(seconds=1)))[0]["ok"]
    assert engine.tick(T0 + timedelta(seconds=2)) == []                      # backoff 2 s after the second failure
    assert drain(engine.tick(T0 + timedelta(seconds=3)))[0]["ok"]
    s = engine.status("i-1")
    assert s["consecutive_failures"] == 0 and s["last_error"] is None and s["last_success_at"]


@pytest.mark.parametrize("category", [ErrorCategory.AUTHENTICATION, ErrorCategory.AUTHORIZATION, ErrorCategory.PROTOCOL,
                                      ErrorCategory.CORE_REJECTED, ErrorCategory.INVALID_SOURCE_DATA])
def test_non_retryable_failure_opens_the_circuit_at_once(category):
    def job(ctx):
        raise failure(category)
    engine = make_engine(stub_registration(sync=job))
    engine.add_instance(cfg())
    engine.start("i-1")
    drain(engine.tick(T0))
    assert engine.status("i-1")["state"] == "FAILED" and engine.status("i-1")["next_run_at"] is None
    assert engine.tick(T0 + timedelta(days=1)) == []                         # no further attempts: no credential hammering


def test_retries_are_bounded():
    def job(ctx):
        raise failure(ErrorCategory.CONNECTION)
    engine = make_engine(stub_registration(sync=job))
    engine.add_instance(cfg(interval=600, max_consecutive_failures=3))
    engine.start("i-1")
    now = T0
    for _ in range(3):
        drain(engine.tick(now))
        now += timedelta(seconds=10)
    assert engine.status("i-1")["state"] == "FAILED" and engine.status("i-1")["consecutive_failures"] == 3


def test_failure_in_one_instance_does_not_touch_another():
    def bad(ctx):
        raise failure(ErrorCategory.AUTHENTICATION)
    engine = make_engine(stub_registration("stub.bad", sync=bad), stub_registration("stub.good"))
    engine.add_instance(cfg("b", adapter="stub.bad")), engine.add_instance(cfg("g", adapter="stub.good", ref="ref2"))
    engine.start("b"), engine.start("g")
    drain(engine.tick(T0))
    assert engine.status("b")["state"] == "FAILED" and engine.status("g")["state"] == "RUNNING"
    assert drain(engine.tick(T0 + timedelta(seconds=60)))[0]["ok"]


def test_unexpected_exception_is_classified_unclassified_and_redacted():
    def job(ctx):
        raise ValueError("saw s3cret-one in the response")
    engine = make_engine(stub_registration(sync=job))
    engine.add_instance(cfg())
    engine.start("i-1")
    drain(engine.tick(T0))
    s = engine.status("i-1")
    assert s["last_error"]["category"] == "UNCLASSIFIED" and "s3cret-one" not in repr(s) and s["state"] == "FAILED"


def test_a_job_must_return_a_sync_outcome():
    engine = make_engine(stub_registration(sync=lambda ctx: {"ok": True}))
    engine.add_instance(cfg())
    engine.start("i-1")
    drain(engine.tick(T0))
    assert engine.status("i-1")["state"] == "FAILED"


# ---- generic runner: multiple adapters through one interface
def test_two_adapters_and_several_instances_run_through_the_same_runtime():
    seen = []
    engine = make_engine(stub_registration("stub.sync", sync=lambda ctx: (seen.append(ctx.instance_id), SyncOutcome(True, 2))[1]),
                         stub_registration("stub.monitor"))
    engine.add_instance(cfg("s1", adapter="stub.sync")), engine.add_instance(cfg("s2", adapter="stub.sync", ref="ref2"))
    engine.add_instance(cfg("m1", adapter="stub.monitor"))
    for i in ("s1", "s2", "m1"):
        engine.start(i)
    results = drain(engine.tick(T0))
    assert len(results) == 3 and all(r["ok"] for r in results)
    assert sorted(seen) == ["s1", "s2"]
    modes = {s["instance_id"]: s["mode"] for s in engine.statuses()}
    assert modes == {"s1": "sync", "s2": "sync", "m1": "health"}


def test_sync_job_receives_the_core_sink_and_no_secret():
    got = {}

    def job(ctx):
        got["sink"] = ctx.sink
        got["ctx"] = repr(ctx)
        return SyncOutcome(True, 0)
    sink = object()
    engine = make_engine(stub_registration(sync=job), sink=sink)
    engine.add_instance(cfg())
    engine.start("i-1")
    drain(engine.tick(T0))
    assert got["sink"] is sink and "s3cret" not in got["ctx"]


def test_status_never_contains_a_credential():
    engine = make_engine(stub_registration())
    engine.add_instance(cfg())
    engine.start("i-1")
    drain(engine.tick(T0))
    assert "s3cret" not in repr(engine.statuses()) and "s3cret" not in repr(engine._get("i-1"))


def test_remove_requires_idle_and_forgets_the_instance():
    engine = make_engine(stub_registration())
    engine.add_instance(cfg())
    engine.start("i-1")
    engine.remove_instance("i-1")
    assert engine.statuses() == []
    with pytest.raises(KeyError):
        engine.status("i-1")


def test_background_scheduler_thread_runs_and_shuts_down():
    done = threading.Event()
    engine = RuntimeEngine(ConnectorRegistry(), SECRETS, poll_seconds=0.01)
    engine.registry.register(stub_registration(sync=lambda ctx: (done.set(), SyncOutcome(True, 0))[1]))
    engine.add_instance(cfg())
    engine.start("i-1")
    engine.run_scheduler()
    assert done.wait(5)
    engine.shutdown()
    assert engine.status("i-1")["state"] == "STOPPED"
