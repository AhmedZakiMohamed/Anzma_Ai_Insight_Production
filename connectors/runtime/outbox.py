"""Durable store-and-forward outbox for every runtime adapter that delivers through the runtime (except one that keeps its own, see ``durable_outbox``).

A batch is written to disk BEFORE Core is called and removed only after Core accepts it, so a Core outage or a restart loses nothing
that was already read. It holds only readings the adapter already took (never vendor history it did not read), no credential and no
raw vendor payload. Core is never claimed to be exactly-once: a batch is re-sent with the SAME ``batch_id`` and unchanged bytes and
Core treats that as an idempotent replay.

Limits (per instance, configurable): ``max_hours`` of data (default 72) and ``max_bytes`` on disk (default 1 GiB). When either is
exceeded the OLDEST batches are dropped and every dropped record is counted (``dropped_records``, also sent in
``source.connector_status`` of later batches). Core rejection of one batch (4xx other than 401/403/429) moves that batch to a small
bounded ``rejected`` area (reason category in the name) and the queue continues; transient errors keep the batch.

Layout inside the instance's state directory: ``pending/<seq>_<records>_<epoch>_<batch_id>.json``, ``rejected/...<CATEGORY>.json``
and ``meta.json`` (counters). The single-writer ``runtime.lock`` of the state directory is what keeps a second process out.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Mapping

from connectors.engine.acceptance import require_full_acceptance
from connectors.engine.errors import ConnectorError
from connectors.sdk import ConnectorFailure, ErrorCategory, classify_exception

log = logging.getLogger("anzma.runtime.outbox")

DEFAULT_MAX_HOURS = 72.0
DEFAULT_MAX_BYTES = 1 << 30
MAX_HOURS_LIMIT = 24 * 90            # Core rejects records older than 90 days by default
MIN_BYTES = 1024
MAX_BATCH_RECORDS = 5000             # Core ingestion limits (INGESTION_CONTRACT)
MAX_BATCH_BYTES = 5 * 1024 * 1024
MAX_DRAIN_BATCHES = 500              # one drain call never runs unbounded
MAX_REJECTED_FILES = 50
_TRANSIENT = frozenset({ErrorCategory.CONNECTION, ErrorCategory.TIMEOUT, ErrorCategory.RATE_LIMITED})
_NAME = re.compile(r"(\d{12})_(\d{5})_(\d{10})_([A-Za-z0-9-]{1,64})\.json")
_BATCH_ID = re.compile(r"[A-Za-z0-9-]{1,64}")
_COUNTERS = ("dropped_records", "dropped_batches", "quarantined_batches", "quarantined_records")


def validate_limits(max_hours: Any, max_bytes: Any) -> None:
    if isinstance(max_hours, bool) or not isinstance(max_hours, (int, float)) or not 0 < max_hours <= MAX_HOURS_LIMIT:
        raise ValueError(f"outbox_max_hours must be greater than 0 and at most {MAX_HOURS_LIMIT}")
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes < MIN_BYTES:
        raise ValueError(f"outbox_max_bytes must be an integer of at least {MIN_BYTES}")


def _body(batch: Mapping[str, Any]) -> bytes:
    return json.dumps(batch, separators=(",", ":"), ensure_ascii=False).encode("utf-8")   # the exact bytes HttpCoreSink sends


def _fsync_dir(path: str) -> None:
    if os.name == "nt":
        return
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _atomic_write(path: str, data: bytes) -> None:
    temporary = path + ".tmp"
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    _fsync_dir(os.path.dirname(path))


@dataclass
class _Entry:
    name: str
    seq: int
    records: int
    epoch: int
    size: int


class Outbox:
    def __init__(self, directory: str, *, max_hours: float = DEFAULT_MAX_HOURS, max_bytes: int = DEFAULT_MAX_BYTES,
                 clock: Callable[[], datetime] | None = None):
        validate_limits(max_hours, max_bytes)
        self.directory, self.max_hours, self.max_bytes = directory, max_hours, max_bytes
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._pending, self._rejected = os.path.join(directory, "pending"), os.path.join(directory, "rejected")
        self._lock = threading.RLock()
        self._last_error: str | None = None
        for path in (directory, self._pending, self._rejected):
            os.makedirs(path, mode=0o700, exist_ok=True)
        self._q: list[_Entry] = []
        top = 0
        for folder in (self._pending, self._rejected):
            for name in os.listdir(folder):
                if name.endswith(".tmp"):                       # a write that never finished: never part of the queue
                    try:
                        os.unlink(os.path.join(folder, name))
                    except OSError:
                        pass
                    continue
                match = _NAME.match(name)
                if match:
                    top = max(top, int(match[1]))
                    if folder == self._pending:
                        self._q.append(_Entry(name, int(match[1]), int(match[2]), int(match[3]), os.path.getsize(os.path.join(folder, name))))
        self._q.sort(key=lambda e: e.seq)
        self._seq = top + 1
        self._meta = {k: 0 for k in _COUNTERS}
        try:
            with open(os.path.join(directory, "meta.json"), "rb") as handle:
                saved = json.loads(handle.read(65536))
            self._meta.update({k: saved[k] for k in _COUNTERS if isinstance(saved.get(k), int) and not isinstance(saved.get(k), bool) and saved[k] >= 0})
        except FileNotFoundError:
            pass
        except (OSError, ValueError, AttributeError):
            log.warning("outbox counters unreadable: starting them from zero")

    # ----------------------------------------------------------------------------------------------- helpers
    def _now(self) -> int:
        return int(self._clock().timestamp())

    def _count(self, **add: int) -> None:
        for key, value in add.items():
            self._meta[key] += value
        _atomic_write(os.path.join(self.directory, "meta.json"), json.dumps(self._meta, sort_keys=True).encode())

    def _drop(self, entries: list[_Entry], why: str) -> None:
        """Counted FIRST, then deleted: a crash in between over-counts a loss and never hides one."""
        if not entries:
            return
        self._count(dropped_records=sum(e.records for e in entries), dropped_batches=len(entries))
        for entry in entries:
            self._q.remove(entry)
            try:
                os.unlink(os.path.join(self._pending, entry.name))
            except OSError:
                pass
        log.warning("outbox %s: dropped %d batch(es), %d record(s) (%s)", os.path.basename(self.directory), len(entries),
                    sum(e.records for e in entries), why)

    def _expire(self) -> None:
        cutoff = self._now() - self.max_hours * 3600
        self._drop([e for e in self._q if e.epoch < cutoff], "older than the age limit")

    def _enforce_size(self) -> None:
        total, doomed = sum(e.size for e in self._q), []
        for entry in self._q:                                    # oldest first
            if total <= self.max_bytes:
                break
            doomed.append(entry)
            total -= entry.size
        self._drop(doomed, "buffer full")

    @staticmethod
    def _fit(batch: dict[str, Any]) -> list[tuple[dict[str, Any], bytes]]:
        body, records = _body(batch), batch["records"]
        if len(records) <= MAX_BATCH_RECORDS and len(body) <= MAX_BATCH_BYTES:
            return [(batch, body)]
        if len(records) <= 1:
            raise ConnectorFailure(ErrorCategory.CORE_REJECTED, "a single record exceeds the Core batch size limit")
        half = len(records) // 2
        return [pair for part in (records[:half], records[half:])
                for pair in Outbox._fit({**batch, "batch_id": str(uuid.uuid4()), "records": part})]

    # ------------------------------------------------------------------------------------------------ queue
    def enqueue(self, batch: Mapping[str, Any]) -> list[str]:
        """Write the batch (split first if over Core's limits) to disk and return the stored batch ids. Nothing is sent."""
        if not isinstance(batch, Mapping) or not isinstance(batch.get("records"), list) or not isinstance(batch.get("batch_id"), str) \
                or not _BATCH_ID.fullmatch(batch["batch_id"]) or not isinstance(batch.get("source"), Mapping):
            raise ConnectorFailure(ErrorCategory.CORE_REJECTED, "the batch is not a valid ingestion batch")
        with self._lock:
            self._expire()
            built = dict(batch)
            waiting, backlog = bool(self._q), sum(e.records for e in self._q)
            if waiting:                                          # older data is waiting: this one is a replay, not live (set BEFORE the first send)
                built["delivery_mode"] = "BACKFILL"
            if waiting or self._meta["dropped_records"]:
                status = {**dict(built["source"].get("connector_status") or {}), "buffered_records": backlog,
                          "dropped_records": self._meta["dropped_records"]}
                built["source"] = {**dict(built["source"]), "connector_status": status}
            stored = []
            for part, body in self._fit(built):
                name = f"{self._seq:012d}_{len(part['records']):05d}_{self._now():010d}_{part['batch_id']}.json"
                _atomic_write(os.path.join(self._pending, name), body)
                self._q.append(_Entry(name, self._seq, len(part["records"]), self._now(), len(body)))
                self._seq += 1
                stored.append(part["batch_id"])
            self._enforce_size()
            return stored

    def _quarantine(self, entry: _Entry, category: ErrorCategory) -> None:
        with self._lock:
            self._count(quarantined_batches=1, quarantined_records=entry.records)
            self._q.remove(entry)
            try:
                os.replace(os.path.join(self._pending, entry.name), os.path.join(self._rejected, f"{entry.name[:-5]}.{category.value}.json"))
            except OSError:
                pass
            old = sorted(os.listdir(self._rejected))[:-MAX_REJECTED_FILES]
            for name in old:
                try:
                    os.unlink(os.path.join(self._rejected, name))
                except OSError:
                    pass
        log.warning("outbox %s: a batch was quarantined (%s), %d record(s)", os.path.basename(self.directory), category.value, entry.records)

    def drain(self, sink: Any, max_batches: int = MAX_DRAIN_BATCHES) -> int:
        """Send the queue oldest first. Returns how many Core accepted. Transient failure: keep and stop. Rejection: quarantine, continue.
        Anything else (authentication, protocol): keep and raise, so the instance's normal failure handling applies."""
        with self._lock:
            self._expire()
            entries = list(self._q[:max_batches])
        self._last_error, sent = None, 0
        for entry in entries:
            try:
                with open(os.path.join(self._pending, entry.name), "rb") as handle:
                    batch = json.loads(handle.read())
            except (OSError, ValueError):                        # a damaged file must not block the queue; it is kept aside, not resent
                self._quarantine(entry, ErrorCategory.INVALID_SOURCE_DATA)
                continue
            try:
                result = dict(sink.submit(batch))
                if result.get("status") == "QUEUED":
                    raise ConnectorError("a queued answer is not Core acceptance", category=ErrorCategory.PROTOCOL)
                require_full_acceptance(result)
            except Exception as exc:   # noqa: BLE001 - classified, never logged with text
                category = classify_exception(exc)
                if category in _TRANSIENT:
                    self._last_error = category.value
                    break
                if category == ErrorCategory.CORE_REJECTED:
                    self._quarantine(entry, category)
                    continue
                self._last_error = category.value
                raise
            with self._lock:
                self._q.remove(entry)
                try:
                    os.unlink(os.path.join(self._pending, entry.name))
                except OSError:
                    pass
            sent += 1
        return sent

    def stats(self) -> dict[str, Any]:
        """Counts, sizes, ages and one error CATEGORY. Never a batch id, a record or any payload text."""
        with self._lock:
            oldest = self._q[0].epoch if self._q else None
            return {"buffered_batches": len(self._q), "buffered_records": sum(e.records for e in self._q),
                    "buffered_bytes": sum(e.size for e in self._q),
                    "oldest_age_seconds": max(0, self._now() - oldest) if oldest is not None else None,
                    **self._meta, "last_drain_error_category": self._last_error,
                    "max_hours": self.max_hours, "max_bytes": self.max_bytes}


class OutboxSink:
    """What an adapter sees as its Core sink: ``submit`` writes the batch to disk, then tries to deliver the whole queue in order.
    The answer is ``QUEUED`` (accepted LOCALLY), never a claim that Core accepted it."""

    def __init__(self, outbox: Outbox, sink: Any):
        self.outbox, self._sink = outbox, sink

    def __repr__(self) -> str:
        return "OutboxSink(...)"

    def submit(self, batch: Mapping[str, Any]) -> Mapping[str, Any]:
        stored = self.outbox.enqueue(batch)
        self.outbox.drain(self._sink)
        return {"status": "QUEUED", "batch_id": stored[0] if stored else batch.get("batch_id"), "counts": {"rejected": 0}, "queued_locally": True}

    def drain(self, max_batches: int = MAX_DRAIN_BATCHES) -> int:
        return self.outbox.drain(self._sink, max_batches)
