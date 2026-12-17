"""The runtime's durable outbox (store-and-forward) for polled adapters. Pure file operations, a fake clock and a fake sink: no network, no Core.

It stores only readings the adapter already took. A full or expired buffer loses its OLDEST data, and every loss is counted.
"""
from __future__ import annotations

import json
import logging
import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from connectors.runtime import InMemorySecretStore, InstanceConfig, RuntimeEngine, SyncOutcome
from connectors.runtime.config import ConfigurationError
from connectors.runtime.outbox import MAX_BATCH_BYTES, MAX_BATCH_RECORDS, Outbox, OutboxSink
from connectors.runtime.registry import ConnectorRegistry
from connectors.sdk import ConnectorFailure, ErrorCategory
from tests.fixtures.runtime_stubs import stub_registration

T0 = datetime(2026, 12, 14, 12, 0, 0, tzinfo=timezone.utc)
SECRET_VALUE = "PAYLOAD-VALUE-98765"


class Clock:
    def __init__(self):
        self.now = T0

    def __call__(self):
        return self.now


def make_batch(n_records=1, value=SECRET_VALUE):
    return {"contract_version": "1.0", "batch_id": str(uuid.uuid4()), "sent_at": "2026-12-14T12:00:00Z",
            "source": {"source_code": "s", "connector": {"name": "c", "version": "1"}}, "building_code": "B", "delivery_mode": "LIVE",
            "records": [{"record_type": "telemetry", "external_id": f"p{i}", "value": value} for i in range(n_records)]}


class FakeSink:
    """Plays a script per call: an exception to raise, or None to accept. Records the exact bytes of EVERY attempt."""

    def __init__(self):
        self.script = []              # consumed first; empty = accept
        self.attempts = []            # (batch_id, bytes)

    def submit(self, batch):
        self.attempts.append((batch["batch_id"], json.dumps(batch, separators=(",", ":"), ensure_ascii=False).encode()))
        outcome = self.script.pop(0) if self.script else None
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome or {"status": "ACCEPTED", "batch_id": batch["batch_id"], "counts": {"accepted": len(batch["records"]), "rejected": 0}}

    @property
    def accepted_ids(self):
        return [b for b, _ in self.attempts]


def down(category=ErrorCategory.CONNECTION):
    return ConnectorFailure(category, "Core ingestion request failed")


def box(tmp_path, clock=None, **kw):
    return Outbox(str(tmp_path / "ob"), clock=clock or Clock(), **kw)


def test_core_down_then_every_batch_arrives_once_in_order_with_the_same_id_and_bytes(tmp_path):
    outbox, sink, ids = box(tmp_path), FakeSink(), []
    sink.script = [down()] * 3                         # Core is down for three intervals (one drain attempt each)
    gate = OutboxSink(outbox, sink)
    for _ in range(3):
        batch = make_batch()
        ids.append(batch["batch_id"])
        assert gate.submit(batch)["status"] == "QUEUED"        # accepted LOCALLY: never reported as Core acceptance
    assert outbox.stats()["buffered_batches"] == 3
    gate.drain()                                       # Core is back
    ok_attempts = sink.attempts[3:]
    assert [b for b, _ in ok_attempts] == ids          # in order, once each, never a new id
    assert outbox.stats()["buffered_batches"] == 0 and outbox.stats()["buffered_records"] == 0
    first_try = {b: raw for b, raw in sink.attempts[:3]}
    assert all(first_try.get(b, raw) == raw for b, raw in ok_attempts)    # byte-identical to the failed attempt


def test_a_batch_built_while_a_backlog_waits_is_marked_backfill_but_the_first_one_keeps_its_mode(tmp_path):
    outbox, sink = box(tmp_path), FakeSink()
    sink.script = [down()] * 2
    gate = OutboxSink(outbox, sink)
    gate.submit(make_batch())
    gate.submit(make_batch())
    gate.drain()
    modes = [json.loads(raw)["delivery_mode"] for _, raw in sink.attempts[2:]]
    assert modes == ["LIVE", "BACKFILL"]


def test_a_restart_in_the_middle_of_an_outage_loses_nothing(tmp_path):
    first, sink = box(tmp_path), FakeSink()
    sink.script = [down(), down()]
    ids = []
    for _ in range(2):
        b = make_batch()
        ids.append(b["batch_id"])
        OutboxSink(first, sink).submit(b)
    second = box(tmp_path)                             # a new process on the same directory
    assert second.stats()["buffered_batches"] == 2
    OutboxSink(second, sink).drain()
    assert [b for b, _ in sink.attempts[2:]] == ids and second.stats()["buffered_batches"] == 0


def test_a_leftover_temp_file_from_a_crash_is_ignored_and_removed(tmp_path):
    first = box(tmp_path)
    first.enqueue(make_batch())
    stray = os.path.join(first.directory, "pending", "x.json.tmp")
    open(stray, "wb").write(b"{half")
    second = box(tmp_path)
    assert second.stats()["buffered_batches"] == 1 and not os.path.exists(stray)


def test_a_full_buffer_drops_the_oldest_and_counts_every_dropped_record(tmp_path):
    size = len(json.dumps(make_batch(2, "x" * 600), separators=(",", ":")).encode())
    outbox = box(tmp_path, max_bytes=int(size * 2.5))
    ids = []
    for _ in range(4):
        b = make_batch(2, "x" * 600)
        ids.append(b["batch_id"])
        outbox.enqueue(b)
    stats = outbox.stats()
    assert stats["buffered_batches"] == 2 and stats["dropped_batches"] == 2 and stats["dropped_records"] == 4
    sink = FakeSink()
    OutboxSink(outbox, sink).drain()
    assert sink.accepted_ids == ids[2:]                # the newest survive
    assert box(tmp_path).stats()["dropped_records"] == 4          # the count survives a restart


def test_data_older_than_the_age_limit_is_dropped_and_counted(tmp_path):
    clock = Clock()
    outbox = box(tmp_path, clock, max_hours=72)
    outbox.enqueue(make_batch(3))
    clock.now = T0 + timedelta(hours=71)
    outbox.enqueue(make_batch(1))
    clock.now = T0 + timedelta(hours=73)
    sink = FakeSink()
    OutboxSink(outbox, sink).drain()
    stats = outbox.stats()
    assert stats["dropped_records"] == 3 and stats["dropped_batches"] == 1 and len(sink.attempts) == 1


def test_a_rejected_batch_is_quarantined_and_the_rest_of_the_queue_continues(tmp_path, caplog):
    outbox, sink, ids = box(tmp_path), FakeSink(), []
    sink.script = [down()] * 3
    gate = OutboxSink(outbox, sink)
    for _ in range(3):
        b = make_batch(2)
        ids.append(b["batch_id"])
        gate.submit(b)
    sink.script = [None, ConnectorFailure(ErrorCategory.CORE_REJECTED, "Core ingestion returned HTTP 422"), None]
    with caplog.at_level(logging.DEBUG):
        gate.drain()
    assert [b for b, _ in sink.attempts[3:]] == ids    # the rejected one was tried once, then skipped
    stats = outbox.stats()
    assert stats["buffered_batches"] == 0 and stats["quarantined_batches"] == 1 and stats["quarantined_records"] == 2
    rejected = os.listdir(os.path.join(outbox.directory, "rejected"))
    assert len(rejected) == 1 and ids[1] in rejected[0] and "CORE_REJECTED" in rejected[0]
    assert SECRET_VALUE not in caplog.text


def test_a_core_response_with_rejected_records_quarantines_the_batch(tmp_path):
    outbox, sink = box(tmp_path), FakeSink()
    sink.script = [down(), {"status": "PARTIAL", "batch_id": "x", "counts": {"accepted": 0, "rejected": 1}}]
    gate = OutboxSink(outbox, sink)
    gate.submit(make_batch())
    gate.drain()
    assert outbox.stats()["quarantined_batches"] == 1 and outbox.stats()["buffered_batches"] == 0


def test_the_rejected_area_is_bounded(tmp_path):
    outbox, sink = box(tmp_path), FakeSink()
    for _ in range(60):
        outbox.enqueue(make_batch())
    sink.script = [ConnectorFailure(ErrorCategory.CORE_REJECTED, "HTTP 413")] * 60
    OutboxSink(outbox, sink).drain(max_batches=100)
    assert len(os.listdir(os.path.join(outbox.directory, "rejected"))) == 50 and outbox.stats()["quarantined_batches"] == 60


@pytest.mark.parametrize("category", [ErrorCategory.CONNECTION, ErrorCategory.TIMEOUT, ErrorCategory.RATE_LIMITED])
def test_a_transient_error_keeps_the_batch_and_stops_the_drain(tmp_path, category):
    outbox, sink = box(tmp_path), FakeSink()
    for _ in range(2):
        outbox.enqueue(make_batch())
    sink.script = [down(category)]
    assert OutboxSink(outbox, sink).drain() == 0
    stats = outbox.stats()
    assert len(sink.attempts) == 1 and stats["buffered_batches"] == 2 and stats["quarantined_batches"] == 0
    assert stats["last_drain_error_category"] == category.value


def test_an_authentication_failure_keeps_the_batch_and_is_raised(tmp_path):
    outbox, sink = box(tmp_path), FakeSink()
    sink.script = [ConnectorFailure(ErrorCategory.AUTHENTICATION, "Core ingestion returned HTTP 401")]
    with pytest.raises(ConnectorFailure):
        OutboxSink(outbox, sink).submit(make_batch())
    assert outbox.stats()["buffered_batches"] == 1 and outbox.stats()["quarantined_batches"] == 0


def test_a_batch_over_the_core_limits_is_split_into_new_batches_before_it_is_stored(tmp_path):
    outbox = box(tmp_path)
    big = make_batch(MAX_BATCH_RECORDS + 1)
    stored = outbox.enqueue(big)
    assert len(stored) == 2 and big["batch_id"] not in stored and outbox.stats()["buffered_records"] == MAX_BATCH_RECORDS + 1
    heavy = make_batch(40, value="x" * 200_000)           # about 8 MB
    sizes = []
    outbox2 = Outbox(str(tmp_path / "ob2"), clock=Clock())
    outbox2.enqueue(heavy)
    for name in os.listdir(os.path.join(outbox2.directory, "pending")):
        sizes.append(os.path.getsize(os.path.join(outbox2.directory, "pending", name)))
    assert len(sizes) >= 2 and max(sizes) <= MAX_BATCH_BYTES


def test_one_record_that_alone_exceeds_the_limit_is_refused_loudly(tmp_path):
    with pytest.raises(ConnectorFailure) as caught:
        box(tmp_path).enqueue(make_batch(1, value="x" * (MAX_BATCH_BYTES + 10)))
    assert caught.value.category == ErrorCategory.CORE_REJECTED


def test_status_and_logs_carry_counts_and_categories_but_never_payload(tmp_path, caplog):
    clock = Clock()
    outbox, sink = box(tmp_path, clock), FakeSink()
    sink.script = [down()]
    with caplog.at_level(logging.DEBUG):
        OutboxSink(outbox, sink).submit(make_batch(2))
        clock.now = T0 + timedelta(seconds=90)
        stats = outbox.stats()
    assert stats["buffered_batches"] == 1 and stats["buffered_records"] == 2 and stats["oldest_age_seconds"] == 90
    assert stats["max_hours"] == 72 and stats["max_bytes"] == 1 << 30 and stats["buffered_bytes"] > 0
    assert SECRET_VALUE not in json.dumps(stats) and SECRET_VALUE not in caplog.text and "batch_id" not in json.dumps(stats)


def test_a_batch_carries_the_running_drop_count_in_connector_status_once_data_was_lost(tmp_path):
    big = "x" * 1500
    size = len(json.dumps(make_batch(1, big), separators=(",", ":")).encode())
    outbox = box(tmp_path, max_bytes=int(size * 1.5))
    outbox.enqueue(make_batch(1, big))
    outbox.enqueue(make_batch(1, big))                # the first one is dropped
    outbox.enqueue(make_batch(1, big))
    sink = FakeSink()
    OutboxSink(outbox, sink).drain()
    status = json.loads(sink.attempts[0][1])["source"]["connector_status"]
    assert status["dropped_records"] >= 1 and "buffered_records" in status


def test_a_corrupt_pending_file_is_quarantined_not_resent_or_blocking(tmp_path):
    outbox, sink = box(tmp_path), FakeSink()
    outbox.enqueue(make_batch())
    name = os.listdir(os.path.join(outbox.directory, "pending"))[0]
    with open(os.path.join(outbox.directory, "pending", name), "wb") as f:
        f.write(b"{not json")
    outbox.enqueue(make_batch())
    OutboxSink(outbox, sink).drain()
    assert len(sink.attempts) == 1 and outbox.stats()["quarantined_batches"] == 1


def test_limits_are_validated(tmp_path):
    for kw in ({"max_hours": 0}, {"max_hours": 24 * 91}, {"max_bytes": 10}, {"max_bytes": True}):
        with pytest.raises(ValueError):
            box(tmp_path, **kw)


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes, symlinks or locking (Linux only)")
def test_buffer_files_are_private(tmp_path):
    outbox = box(tmp_path)
    outbox.enqueue(make_batch())
    pending = os.path.join(outbox.directory, "pending")
    assert os.stat(outbox.directory).st_mode & 0o077 == 0
    assert all(os.stat(os.path.join(pending, n)).st_mode & 0o077 == 0 for n in os.listdir(pending))


# ------------------------------------------------------------------------------------------------ through the runtime
def engine_for(tmp_path, sink, job, **config):
    registry = ConnectorRegistry()
    registry.register(stub_registration("stub.one", sync=job))
    clock = Clock()
    engine = RuntimeEngine(registry, InMemorySecretStore({"vendor": "v"}), sink, clock=clock, outbox_dir=str(tmp_path / "outbox"))
    engine.add_instance(InstanceConfig("one", "stub.one", {"endpoint": "e"}, {"key": "vendor"}, 60.0, **config))
    engine.start("one")
    return engine, clock


def test_the_runtime_buffers_through_an_outage_and_drains_even_when_a_later_read_returns_nothing(tmp_path):
    sink, sent = FakeSink(), []
    reads = iter([True, True, False])

    def job(ctx):
        if next(reads):
            b = make_batch()
            sent.append(b["batch_id"])
            ctx.sink.submit(b)
        return SyncOutcome(True, 1, None)
    sink.script = [down()] * 2
    engine, clock = engine_for(tmp_path, sink, job)
    for _ in range(3):
        for future in engine.tick(clock.now):
            future.result()
        status = engine.status("one")
        clock.now += timedelta(seconds=61)
    assert status["outbox"]["buffered_batches"] == 0       # the third run read nothing but still drained the backlog
    assert sink.accepted_ids[2:] == sent and status["state"] == "RUNNING"
    json.dumps(status)                                       # serialisable, and free of payload
    assert SECRET_VALUE not in json.dumps(status)


def test_without_an_outbox_directory_the_sink_is_used_directly_and_status_has_no_outbox(tmp_path):
    seen = []

    def job(ctx):
        seen.append(ctx.sink)
        return SyncOutcome(True, 0, None)
    registry = ConnectorRegistry()
    registry.register(stub_registration("stub.one", sync=job))
    sink = FakeSink()
    engine = RuntimeEngine(registry, InMemorySecretStore({"vendor": "v"}), sink, clock=Clock())
    engine.add_instance(InstanceConfig("one", "stub.one", {"endpoint": "e"}, {"key": "vendor"}, 60.0))
    engine.start("one")
    engine.tick(T0)
    engine.scheduler.shutdown(wait=True)
    assert seen == [sink] and engine.status("one")["outbox"] is None


def test_an_adapter_with_its_own_outbox_is_not_wrapped(tmp_path):
    from dataclasses import replace
    seen = []
    registry = ConnectorRegistry()
    reg = stub_registration("stub.one", sync=lambda ctx: (seen.append(ctx.sink), SyncOutcome(True, 0, None))[1])
    registry.register(replace(reg, durable_outbox=False))
    sink = FakeSink()
    engine = RuntimeEngine(registry, InMemorySecretStore({"vendor": "v"}), sink, clock=Clock(), outbox_dir=str(tmp_path / "ob"))
    engine.add_instance(InstanceConfig("one", "stub.one", {"endpoint": "e"}, {"key": "vendor"}, 60.0))
    engine.start("one")
    engine.tick(T0)
    engine.scheduler.shutdown(wait=True)
    assert seen == [sink] and engine.status("one")["outbox"] is None


def test_per_instance_limits_are_validated_and_applied(tmp_path):
    registry = ConnectorRegistry()
    registry.register(stub_registration("stub.one", sync=lambda ctx: SyncOutcome(True, 0, None)))
    engine = RuntimeEngine(registry, InMemorySecretStore({"vendor": "v"}), FakeSink(), clock=Clock(), outbox_dir=str(tmp_path / "ob"))
    for bad in ({"outbox_max_hours": 0}, {"outbox_max_bytes": 5}, {"outbox_max_hours": True}):
        with pytest.raises(ConfigurationError):
            engine.add_instance(InstanceConfig("bad", "stub.one", {"endpoint": "e"}, {"key": "vendor"}, 60.0, **bad))
    engine.add_instance(InstanceConfig("one", "stub.one", {"endpoint": "e"}, {"key": "vendor"}, 60.0, outbox_max_hours=24, outbox_max_bytes=5_000_000))
    engine.start("one")
    stats = engine.status("one")["outbox"]
    assert stats["max_hours"] == 24 and stats["max_bytes"] == 5_000_000
