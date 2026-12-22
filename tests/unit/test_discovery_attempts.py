"""discover_now, retry rules, state and due selection (steps 2b.10 / 2b.11): fake gateway, fake store, injected clock, no network,
no sleeping, no database."""
import logging
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # tests/ (for fakes.*)
from app.boxes.discovery import api  # noqa: E402
from app.boxes.discovery.api import DiscoveryError, DiscoveryRun, GatewayError  # noqa: E402
from app.boxes.discovery.errors import GATEWAY_CODES  # noqa: E402
from app.boxes.discovery.impl import attempts as att  # noqa: E402
from fakes.db import FakeDb  # noqa: E402
from fakes.discovery import MemoryStore  # noqa: E402
from fakes.discovery_class import ClassStore  # noqa: E402

T0 = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
MAP = (("S1", "inst-1", "vendor.conn"), ("S2", "inst-2", "vendor.conn"))
MIN5, HOUR = timedelta(minutes=5), timedelta(hours=1)


class Clock:
    def __init__(self):
        self.t = T0

    def __call__(self):
        return self.t

    def tick(self, delta):
        self.t += delta


def snap(**over):
    return {"scope": "local_server", "evidence_origin": "live_customer_site", "connector_id": "vendor.conn",
            "generated_at": T0.isoformat().replace("+00:00", "Z"), "assets": [], **over}


class Gateway:
    def __init__(self, *outcomes):
        self.outcomes, self.calls, self.started = list(outcomes), [], None   # started: runtime start time, or a GatewayError

    def runtime_started_at(self):
        if isinstance(self.started, Exception):
            raise self.started
        return self.started

    def discover(self, instance_id):
        self.calls.append(instance_id)
        out = self.outcomes.pop(0) if self.outcomes else snap()
        if isinstance(out, Exception):
            raise out
        return out


class StoreError(Exception):   # the shape of the Ingestion error: a status and a code
    def __init__(self, status):
        super().__init__("store text canary")
        self.status, self.code = status, "X"


class Store:
    def __init__(self, *errors):
        self.errors, self.stored = list(errors), []

    def store(self, source_code, body):
        if self.errors and (err := self.errors.pop(0)):
            raise err
        self.stored.append((source_code, body))


class World:
    """Attempts over fakes; ``runs`` is what the run step has stored (source -> list of DiscoveryRun)."""

    def __init__(self, *outcomes, store_errors=(), complete=True, gateway=True, classify_errors=()):
        self.clock, self.runs, self.complete = Clock(), {}, complete
        self.classified, self.class_errors = [], list(classify_errors)
        self.gateway = Gateway(*outcomes)
        self.store = Store(*store_errors)
        self.a = self.build(self.gateway if gateway else None)

    def build(self, gateway):
        return att.Attempts(gateway, self.store, MAP, self._run, self._last_run, self.clock, self._classify)

    def _classify(self, source):
        self.classified.append(source)
        if self.class_errors and (err := self.class_errors.pop(0)):
            raise err

    def _run(self, source):
        runs = self.runs.setdefault(source, [])
        runs.append(DiscoveryRun(len(runs) + 1, source, self.clock(), self.complete, 3, 3, 0, 0, 0))
        return runs[-1]

    def _last_run(self, source):
        r = self.runs.get(source)
        return (r[-1].run_id, r[-1].created_at) if r else None

    def fail(self, source="S1"):
        with pytest.raises(DiscoveryError) as e:
            self.a.discover_now(source)
        return e.value


def test_success_stores_the_snapshot_runs_the_tree_and_is_ok():
    w = World()
    run = w.a.discover_now("S1")
    assert run.node_count == 3 and w.gateway.calls == ["inst-1"] and [s for s, _ in w.store.stored] == ["S1"]
    s = w.a.state("S1")
    assert (s.status, s.last_run_id, s.last_error_code, s.attempts, s.next_attempt_at) == ("ok", 1, None, 0, None)


@pytest.mark.parametrize("code,retry", sorted(GATEWAY_CODES.items()))
def test_each_gateway_error_class_retries_or_stops(code, retry):
    w = World(GatewayError(code))
    exc = w.fail()
    assert (exc.status, exc.code) == ((503, "RUNTIME_NOT_CONFIGURED") if code == "NOT_CONFIGURED" else (502, "DISCOVERY_FAILED"))
    assert exc.reason in (None, code)
    s = w.a.state("S1")
    assert (s.status, s.last_error_code) == ("retrying" if retry else "failed", code)
    assert (s.next_attempt_at == T0 + MIN5) is retry and not w.runs
    assert ("S1" in w.a.sources_due()) is False   # nothing due yet: retry waits, stop does not retry


def test_five_minute_wait_then_due_then_success():
    w = World(GatewayError("UNREACHABLE"))
    w.fail()
    w.runs["S1"] = []   # has no run
    w.clock.tick(MIN5 - timedelta(seconds=1))
    assert "S1" not in w.a.sources_due()
    w.clock.tick(timedelta(seconds=1))
    assert "S1" in w.a.sources_due()
    assert w.a.run_due()["S1"] == "ok" and w.a.state("S1").status == "ok"


@pytest.mark.parametrize("retry_after,wait", [(None, 300), (60, 300), (600, 600), (5000, 900)])
def test_a_429_retry_after_wins_when_longer_and_is_capped(retry_after, wait):
    w = World(GatewayError("RATE_LIMITED", retry_after=retry_after))
    w.fail()
    assert w.a.state("S1").next_attempt_at == T0 + timedelta(seconds=wait)


def test_a_timeout_stops_after_three_in_a_row_and_an_explicit_call_tries_again():
    w = World(*[GatewayError("TIMEOUT")] * 3, snap())
    for n in (1, 2, 3):
        w.fail()
        s = w.a.state("S1")
        assert (s.status, s.attempts) == (("retrying" if n < 3 else "failed"), n)
        w.clock.tick(MIN5)
    assert w.a.sources_due() == ["S2"]     # S1 is stopped; S2 has no run
    assert w.a.discover_now("S1").run_id == 1 and w.a.state("S1").status == "ok"


def test_an_unreachable_runtime_never_stops():
    w = World(*[GatewayError("UNREACHABLE")] * 10)
    for _ in range(10):
        w.fail()
        w.clock.tick(MIN5)
    assert w.a.state("S1").status == "retrying" and w.a.state("S1").attempts == 10


def test_an_incomplete_tree_is_retried_once_after_an_hour_then_stays_unverified():
    w = World(complete=False)
    w.a.discover_now("S1")
    s = w.a.state("S1")
    assert (s.status, s.last_error_code, s.next_attempt_at) == ("unverified", "INCOMPLETE", T0 + HOUR)
    w.clock.tick(HOUR - timedelta(seconds=1))
    assert "S1" not in w.a.sources_due()
    w.clock.tick(timedelta(seconds=1))
    assert "S1" in w.a.sources_due()
    w.a.run_due()
    s = w.a.state("S1")
    assert (s.status, s.next_attempt_at, w.gateway.calls.count("inst-1")) == ("unverified", None, 2)
    w.clock.tick(10 * HOUR)
    assert "S1" not in w.a.sources_due()


def test_a_store_outage_retries_the_store_only_and_walks_once():
    w = World(store_errors=[StoreError(503), StoreError(503), None])
    for _ in range(2):
        assert w.fail().code == "SERVICE_UNAVAILABLE"
        assert w.a.state("S1").status == "retrying"
        w.clock.tick(MIN5)
    assert w.a.discover_now("S1").run_id == 1
    assert len(w.gateway.calls) == 1 and len(w.store.stored) == 1 and w.a.state("S1").status == "ok"


@pytest.mark.parametrize("status,code", [(404, "SOURCE_NOT_FOUND"), (403, "SOURCE_DISABLED"), (422, "SNAPSHOT_REJECTED"), (409, "SNAPSHOT_REJECTED")])
def test_ingestion_errors_map_to_fixed_stop_errors_and_the_copy_is_dropped(status, code):
    w = World(store_errors=[StoreError(status)])
    exc = w.fail()
    assert exc.code == code and "canary" not in exc.message
    assert w.a.state("S1").status == "failed" and not w.runs
    w.a.discover_now("S1")
    assert len(w.gateway.calls) == 2    # walked again: a rejected copy is not kept


@pytest.mark.parametrize("over", [{"scope": "site"}, {"evidence_origin": "lab_restored_backup"}, {"connector_id": "other"},
                                  {"generated_at": "2099-01-01T00:00:00Z"}])
def test_a_snapshot_failing_the_trusted_checks_is_a_stop_and_nothing_is_stored(over):
    w = World(snap(**over))
    assert w.fail().code == "SNAPSHOT_REJECTED"
    assert w.a.state("S1").status == "failed" and not w.store.stored and not w.runs


def test_state_vocabulary_and_restart():
    w = World()
    assert w.a.state("S1").status == "never_run"
    w.a.discover_now("S1")
    assert w.a.state("S1").status == "ok"
    fresh = w.build(w.gateway)       # a Core restart: memory is gone, the run remains
    s = fresh.state("S1")
    assert (s.status, s.last_run_id, s.last_good_run_at) == ("unverified", 1, T0)
    assert fresh.sources_due() == ["S2"]    # O5: no refresh walk for a source that has a run


def test_a_failed_discovery_never_reports_ok_even_after_an_earlier_success():
    w = World(snap(), GatewayError("SOURCE_AUTH_FAILED"))
    w.a.discover_now("S1")
    w.fail()
    s = w.a.state("S1")
    assert s.status == "failed" and s.last_good_run_at == T0 and s.last_run_id == 1


def test_sources_due_no_run_is_due_even_when_the_runtime_is_down():
    w = World(*[GatewayError("UNREACHABLE")] * 2)
    assert w.a.sources_due() == ["S1", "S2"]
    assert w.a.run_due() == {"S1": "UNREACHABLE", "S2": "UNREACHABLE"}
    assert w.a.sources_due() == []
    w.clock.tick(MIN5)
    assert w.a.sources_due() == ["S1", "S2"]


def test_a_runtime_started_after_the_newest_run_makes_the_source_due_once():
    w = World()
    w.a.run_due()
    w.clock.tick(HOUR)
    w.gateway.started = w.clock() - MIN5                       # started after the run, before now
    assert w.a.sources_due() == ["S1", "S2"] and w.a.run_due() == {"S1": "ok", "S2": "ok"}
    assert w.a.sources_due() == []                              # the new runs are newer than the start: no loop
    assert len(w.gateway.calls) == 4


def test_a_runtime_started_before_the_newest_run_or_saying_nothing_is_not_a_reason():
    w = World()
    w.a.run_due()
    w.clock.tick(HOUR)
    for started in (T0 - MIN5, T0, None):
        w.gateway.started = started
        assert w.a.sources_due() == []


def test_a_restart_makes_a_source_with_a_stored_run_due_after_a_core_restart():
    w = World()
    w.a.discover_now("S1")
    fresh = w.build(w.gateway)                                   # Core restarted: no in-memory success
    w.gateway.started = T0 + MIN5
    assert fresh.sources_due() == ["S1", "S2"]


def test_an_unreachable_runtime_is_not_a_reason_and_no_source_fails():
    w = World()
    w.a.run_due()
    w.gateway.started = GatewayError("UNREACHABLE")
    assert w.a.sources_due() == [] and w.a.state("S1").status == "ok"


def test_a_restart_discovery_refused_too_soon_is_retried_after_the_runtimes_wait():
    w = World(snap(), snap(), GatewayError("RATE_LIMITED", retry_after=600))
    w.a.run_due()
    w.clock.tick(MIN5)
    w.gateway.started = w.clock()
    assert w.a.run_due() == {"S1": "RATE_LIMITED", "S2": "ok"}
    s = w.a.state("S1")
    assert s.status == "retrying" and s.next_attempt_at == w.clock() + timedelta(seconds=600)
    assert w.a.sources_due() == []
    w.clock.tick(timedelta(seconds=600))
    assert w.a.sources_due() == ["S1"]


def test_no_runtime_means_not_configured_and_nothing_is_due():
    w = World(gateway=False)
    assert w.a.sources_due() == []
    with pytest.raises(DiscoveryError) as e:
        w.a.discover_now("S1")
    assert (e.value.status, e.value.code) == (503, "RUNTIME_NOT_CONFIGURED")


def test_unmapped_source_and_concurrent_call():
    w = World()
    with pytest.raises(DiscoveryError) as e:
        w.a.discover_now("nope")
    assert (e.value.status, e.value.code) == (404, "SOURCE_NOT_MAPPED")
    w.a._busy.add("S1")
    assert w.fail().code == "DISCOVERY_IN_PROGRESS"
    assert "S1" not in w.a.sources_due()


def test_repeated_tls_failure_logs_the_fixed_code_only(caplog):
    w = World(*[GatewayError("TLS_FAILED")] * 2)
    with caplog.at_level(logging.INFO, logger="anzma.discovery"):
        w.fail()
        assert not caplog.records
        w.fail()
    assert [r.getMessage() for r in caplog.records] == ["discovery keeps failing: TLS_FAILED"]


def test_a_bad_token_stops_the_pass_after_one_call_and_schedules_no_retry(caplog):
    w = World(*[GatewayError("AUTH_FAILED")] * 5)
    w.a._map = {f"S{i}": (f"inst-{i}", "vendor.conn") for i in range(5)}
    with caplog.at_level(logging.INFO, logger="anzma.discovery"):
        assert w.a.run_due() == {"S0": "AUTH_FAILED"}
    assert len(w.gateway.calls) == 1
    s = w.a.state("S0")
    assert (s.status, s.last_error_code, s.next_attempt_at) == ("failed", "AUTH_FAILED", None)
    assert [r.getMessage() for r in caplog.records] == ["discovery keeps failing: AUTH_FAILED"]
    w.clock.tick(10 * HOUR)
    assert "S0" not in w.a.sources_due() and w.a.sources_due() == ["S1", "S2", "S3", "S4"]


def test_errors_and_logs_carry_no_snapshot_token_or_path(caplog):
    secret = snap(assets=[{"name": "SECRET-NAME", "path": "/secret/path"}], scope="site", token="TOKEN-CANARY")
    w = World(secret)
    with caplog.at_level(logging.DEBUG, logger="anzma.discovery"):
        exc = w.fail()
    text = repr(vars(exc)) + str(exc) + caplog.text + repr(w.a.state("S1"))
    assert not any(x in text for x in ("SECRET-NAME", "/secret/path", "TOKEN-CANARY"))


def test_an_unexpected_failure_is_recorded_and_the_other_source_still_runs():
    w = World()
    w.gateway.outcomes = [RuntimeError("boom"), snap()]
    out = w.a.run_due()
    assert out == {"S1": "INTERNAL", "S2": "ok"} and w.a.state("S1").status == "retrying"


def test_the_box_runs_discover_now_and_health_is_degraded_while_failing(monkeypatch):
    mem = ClassStore().apply(monkeypatch)
    clock = Clock()

    class Mem(Store):
        def store(self, source_code, body):
            mem.snapshots[1] = ({"snapshot_pk": 9, "complete": True}, [{"external_id": "d1", "asset_type": "device", "name": "D1",
                                  "parent_external_id": None, "location": "/d1", "point_count": 1, "unmapped": False}])

    gateway = Gateway(GatewayError("UNREACHABLE"), snap())
    box = api.discovery_box(FakeDb(), inventory_store=Mem(), gateway=gateway, source_map=MAP[:1])
    box._attempts._now = clock
    assert box.health()["status"] == "ok" and box.discovery_state("S1").status == "never_run"
    with pytest.raises(DiscoveryError):
        box.discover_now("S1")
    h = box.health()
    assert h["status"] == "degraded" and h["checks"][1]["message"] == "discovery failed: 0, retrying: 1"
    clock.tick(MIN5)
    assert box.run_due() == {"S1": "ok"} and mem.runs[0]["node_count"] == 1
    assert box.health()["status"] == "ok" and box.discovery_state("S1").status == "ok"
    assert box.sources_due() == []


def test_classification_runs_after_a_success_only():
    w = World(GatewayError("UNREACHABLE"))
    w.fail()
    assert w.classified == []                       # a failed (retrying) discovery does not classify
    w.clock.tick(MIN5)
    w.a.discover_now("S1")
    assert w.classified == ["S1"] and w.a.class_failures() == 0


def test_a_failed_store_does_not_classify():
    w = World(store_errors=[StoreError(503)])
    w.fail()
    assert w.classified == []


@pytest.mark.parametrize("err,code", [(DiscoveryError(422, "TOO_MANY_ASSETS", "m"), "TOO_MANY_ASSETS"), (RuntimeError("boom secret"), "INTERNAL")])
def test_a_classification_failure_does_not_fail_the_discovery(err, code, caplog):
    w = World(classify_errors=[err])
    with caplog.at_level(logging.WARNING, logger="anzma.discovery"):
        run = w.a.discover_now("S1")
    assert run.run_id == 1 and w.a.state("S1").status == "ok" and w.a.class_failures() == 1
    assert code in caplog.text and "boom secret" not in caplog.text
    w.clock.tick(MIN5)
    w.a.discover_now("S1")                          # the next success classifies again and clears the failure
    assert w.a.class_failures() == 0


class Mem(Store):
    def __init__(self, mem):
        super().__init__()
        self.mem = mem

    def store(self, source_code, body):
        self.mem.snapshots[1] = ({"snapshot_pk": 9, "complete": True}, [{"external_id": "d1", "asset_type": "device", "name": "D1",
                                  "parent_external_id": None, "location": "/d1", "point_count": 1, "unmapped": False}])


def test_the_box_classifies_after_discover_now_and_not_after_a_direct_run(monkeypatch):
    mem = ClassStore().apply(monkeypatch)
    box = api.discovery_box(FakeDb(), inventory_store=Mem(mem), gateway=Gateway(), source_map=MAP[:1])
    box.discover_now("S1")
    assert len(mem.class_runs) == 1 and mem.class_runs[0]["run_id"] == 1 and box.health()["status"] == "ok"
    box.run_discovery_from_inventory("S1")
    assert len(mem.class_runs) == 1                 # only discover_now classifies


def test_health_shows_a_degraded_classification_check_while_discovery_stays_ok(monkeypatch):
    mem = ClassStore(class_schema_ready=False).apply(monkeypatch)   # migration 029 missing: classification cannot run
    box = api.discovery_box(FakeDb(), inventory_store=Mem(mem), gateway=Gateway(), source_map=MAP[:1])
    box.discover_now("S1")
    h = box.health()
    assert box.discovery_state("S1").status == "ok" and mem.runs[0]["node_count"] == 1 and not mem.class_runs
    assert h["status"] == "degraded" and h["checks"][-1] == {"name": "classification", "ok": False, "latency_ms": None,
                                                             "message": "classification failed after discovery: 1"}


def test_test_data_is_refused_unless_the_switch_is_on_and_is_then_read_as_test_data():
    lab = snap(evidence_origin="lab_restored_backup")
    w = World(lab)
    assert w.fail().code == "SNAPSHOT_REJECTED" and w.store.stored == []
    w, seen = World(lab), []
    w.a = att.Attempts(w.gateway, w.store, MAP, lambda source, **kw: seen.append(kw) or w._run(source), w._last_run, w.clock,
                       accept_test_data=True)
    w.a.discover_now("S1")
    assert [s for s, _ in w.store.stored] == ["S1"] and seen == [{"evidence_origin": "lab_restored_backup"}]
