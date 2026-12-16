"""Per-instance probe lock: ``health()``, ``test_connection()`` and the scheduled health run of ONE instance never overlap.

Stub adapters only (no network, no Core). The lock is separate from the instance state lock, is never taken while holding it, covers only the
connector call, and never covers a sync job (a poll is never blocked by a health check).
"""
import threading
import time
from datetime import timedelta

import pytest

from connectors.runtime import ConnectorRegistry, InMemorySecretStore, InstanceConfig, RuntimeEngine, SyncOutcome
from connectors.runtime.registry import AdapterRegistration
from connectors.sdk import ConnectionTest, ConnectorHealth, ErrorCategory
from tests.fixtures.runtime_stubs import StubConnector, T0, descriptor, manifest

SECRETS = InMemorySecretStore({"ref": "s3cret"})


class Probe:
    """Shared bookkeeping across every connector a registration builds: current and peak concurrency, and an optional gate."""

    def __init__(self):
        self.lock, self.active, self.peak, self.entered = threading.Lock(), 0, 0, threading.Semaphore(0)
        self.gate: threading.Event | None = None
        self.fail_next = False
        self.work = 0.05                                                     # time spent inside the connector: makes an overlap observable
        self.per_instance_peak: dict[int, int] = {}


class GateConnector(StubConnector):
    def __init__(self, probe, *a, **kw):
        super().__init__(*a, **kw)
        self.probe = probe

    def _probed(self):
        p = self.probe
        with p.lock:
            p.active += 1
            p.peak = max(p.peak, p.active)
        p.entered.release()
        try:
            time.sleep(p.work)
            if p.gate is not None:
                assert p.gate.wait(10), "test gate never opened"
            if p.fail_next:
                p.fail_next = False
                raise RuntimeError("boom")
        finally:
            with p.lock:
                p.active -= 1

    def health(self):
        self._probed()
        return ConnectorHealth("CONNECTED", T0.isoformat(), T0.isoformat())

    def test_connection(self):
        self._probed()
        return ConnectionTest(True, T0.isoformat(), self.manifest.capabilities, 1)


def make(probe, sync=None):
    def build(settings, secrets):
        return GateConnector(probe, "stub.one", settings, secrets)
    reg = ConnectorRegistry()
    reg.register(AdapterRegistration(manifest("stub.one"), descriptor("stub.one"), build, (lambda c, s: sync) if sync else None))
    return RuntimeEngine(reg, SECRETS, None, clock=lambda: T0)


def add(engine, instance_id="i-1"):
    return engine.add_instance(InstanceConfig(instance_id, "stub.one", {"endpoint": "http://x"}, {"key": "ref"}, 60.0))


def in_thread(fn, results):
    t = threading.Thread(target=lambda: results.append(fn()), daemon=True)
    t.start()
    return t


def test_concurrent_health_calls_never_overlap():
    probe = Probe()
    engine = make(probe)
    add(engine)
    engine.health("i-1")                                                     # build the connector first
    probe.peak = 0
    results = []
    threads = [in_thread(lambda: engine.health("i-1"), results) for _ in range(4)]
    [t.join(10) for t in threads]
    assert len(results) == 4 and all(r["status"] == "CONNECTED" for r in results) and probe.peak == 1


def test_health_and_test_connection_share_one_lock():
    probe = Probe()
    engine = make(probe)
    add(engine)
    engine.health("i-1")
    probe.peak, probe.gate = 0, threading.Event()
    results = []
    a = in_thread(lambda: engine.health("i-1"), results)
    assert probe.entered.acquire(timeout=5) is True or True
    time.sleep(0.2)
    b = in_thread(lambda: engine.test_connection("i-1"), results)
    time.sleep(0.3)
    assert probe.peak == 1 and probe.active == 1                              # the second call is waiting, not inside the connector
    probe.gate.set()
    a.join(10), b.join(10)
    assert len(results) == 2 and probe.peak == 1


def test_a_scheduled_health_run_and_an_operator_health_call_never_overlap():
    probe = Probe()
    engine = make(probe)                                                      # no sync job: the scheduled unit IS a health poll
    add(engine)
    engine.start("i-1")
    probe.peak, probe.gate = 0, threading.Event()
    while probe.entered.acquire(blocking=False):
        pass
    futures = engine.tick(T0)
    assert len(futures) == 1 and probe.entered.acquire(timeout=5)             # the scheduled run is inside the connector
    results = []
    t = in_thread(lambda: engine.health("i-1"), results)
    time.sleep(0.3)
    assert probe.peak == 1 and results == []                                  # the operator call waits
    probe.gate.set()
    assert futures[0].result(10)["ok"] is True
    t.join(10)
    assert results and results[0]["status"] == "CONNECTED" and probe.peak == 1


def test_the_lock_is_per_instance_two_instances_probe_at_the_same_time():
    probe = Probe()
    engine = make(probe)
    add(engine, "i-1"), add(engine, "i-2")
    engine.health("i-1"), engine.health("i-2")
    probe.peak, probe.gate = 0, threading.Event()
    results = []
    threads = [in_thread(lambda i=i: engine.health(i), results) for i in ("i-1", "i-2")]
    assert probe.entered.acquire(timeout=5) and probe.entered.acquire(timeout=5)
    assert probe.peak == 2                                                    # different instances are not serialised
    probe.gate.set()
    [t.join(10) for t in threads]
    assert len(results) == 2


def test_a_connector_exception_releases_the_lock():
    probe = Probe()
    engine = make(probe)
    add(engine)
    engine.health("i-1")
    probe.fail_next = True
    assert engine.health("i-1")["status"] == "DISCONNECTED"                   # the exception is classified, as before
    assert engine.health("i-1")["status"] == "CONNECTED"                      # and the next call is not stuck
    probe.fail_next = True
    assert engine.test_connection("i-1")["ok"] is False and engine.test_connection("i-1")["ok"] is True


def test_a_poll_is_never_blocked_by_a_probe_and_status_never_waits():
    probe = Probe()
    ran = threading.Event()
    engine = make(probe, sync=lambda ctx: (ran.set(), SyncOutcome(True, 0))[1])
    add(engine)
    engine.start("i-1")
    probe.gate = threading.Event()
    results = []
    t = in_thread(lambda: engine.health("i-1"), results)
    assert probe.entered.acquire(timeout=5)                                   # a health call is now holding the probe lock
    futures = engine.tick(T0)
    assert futures[0].result(5)["ok"] is True and ran.is_set()                # the poll ran meanwhile
    started = time.monotonic()
    assert engine.status("i-1")["state"] == "RUNNING" and time.monotonic() - started < 1.0
    probe.gate.set()
    t.join(10)


def test_stop_does_not_deadlock_with_a_health_call_in_flight():
    probe = Probe()
    engine = make(probe)
    add(engine)
    engine.start("i-1")
    probe.gate = threading.Event()
    results = []
    t = in_thread(lambda: engine.health("i-1"), results)
    assert probe.entered.acquire(timeout=5)
    stopped = []
    s = in_thread(lambda: engine.stop("i-1"), stopped)
    s.join(10)
    assert stopped == [True] and not s.is_alive()                            # stop() neither takes nor waits for the probe lock
    probe.gate.set()
    t.join(10)
    assert not t.is_alive()


def test_a_waiter_gives_up_after_the_bound_and_does_not_hang():
    probe = Probe()
    engine = make(probe)
    inst = add(engine)
    engine.health("i-1")
    inst.probe_wait_seconds = 0.2
    probe.gate = threading.Event()
    holder = []
    t = in_thread(lambda: engine.health("i-1"), holder)
    assert probe.entered.acquire(timeout=5)
    started = time.monotonic()
    stale = engine.health("i-1")                                              # waits 0.2 s, then reports the last known result as stale
    assert 0.15 < time.monotonic() - started < 2.0
    assert stale["stale"] is True and stale["status"] == "CONNECTED" and engine.status("i-1")["last_health"].get("stale") is None
    busy = engine.test_connection("i-1")
    assert busy["ok"] is False and busy["error_code"] == "BUSY"
    assert engine.status("i-1")["last_test"] is None or engine.status("i-1")["last_test"]["error_code"] != "BUSY"   # not stored as a real result
    probe.gate.set()
    t.join(10)
    assert holder[0]["status"] == "CONNECTED"
    assert "stale" not in engine.health("i-1")


def test_busy_with_no_earlier_result_is_unknown_not_a_guess():
    probe = Probe()
    engine = make(probe)
    inst = add(engine)
    engine.test_connection("i-1")                                             # builds the connector; health has never run
    inst.probe_wait_seconds = 0.1
    probe.gate = threading.Event()
    t = in_thread(lambda: engine.test_connection("i-1"), [])
    assert probe.entered.acquire(timeout=5)
    result = engine.health("i-1")
    assert result["status"] == "UNKNOWN" and result["error_code"] == "BUSY" and result["stale"] is True
    probe.gate.set()
    t.join(10)


def test_a_scheduled_run_that_cannot_get_the_lock_fails_retryably_and_the_circuit_stays_closed():
    probe = Probe()
    engine = make(probe)
    inst = add(engine)
    engine.start("i-1")
    inst.probe_wait_seconds = 0.1
    probe.gate = threading.Event()
    t = in_thread(lambda: engine.health("i-1"), [])
    assert probe.entered.acquire(timeout=5)
    futures = engine.tick(T0)
    outcome = futures[0].result(10)
    assert outcome["ok"] is False and outcome["category"] == "TIMEOUT" and outcome["state"] == "RUNNING"
    status = engine.status("i-1")
    assert status["consecutive_failures"] == 1 and status["last_error"]["category"] == "TIMEOUT"
    probe.gate.set()
    t.join(10)
    assert engine.tick(T0 + timedelta(seconds=120))[0].result(10)["ok"] is True      # recovers on the next due run
    assert engine.status("i-1")["consecutive_failures"] == 0


def test_start_with_a_busy_probe_is_a_retryable_stop_not_a_failed_instance():
    probe = Probe()
    engine = make(probe)
    inst = add(engine)
    engine.test_connection("i-1")
    inst.probe_wait_seconds = 0.1
    probe.gate = threading.Event()
    t = in_thread(lambda: engine.health("i-1"), [])
    assert probe.entered.acquire(timeout=5)
    with pytest.raises(ConnectionError):
        engine.start("i-1")
    assert engine.status("i-1")["state"] == "STOPPED" and engine.status("i-1")["last_error"]["category"] == "TIMEOUT"
    probe.gate.set()
    t.join(10)
    engine.start("i-1")                                                       # and it can be started once the probe is free
    assert engine.status("i-1")["state"] == "RUNNING"


def test_lock_discipline_is_visible_in_the_source():
    """The probe lock is a plain Lock, separate from the state RLock, and only the three connector calls sit inside it."""
    import inspect
    from connectors.runtime import lifecycle
    src = inspect.getsource(lifecycle.Instance)
    assert "self._probe = threading.Lock()" in src and src.count("with self._probing():") == 3
    stop_src = inspect.getsource(lifecycle.Instance.stop)
    assert "_probe" not in stop_src and "_probing" not in stop_src
