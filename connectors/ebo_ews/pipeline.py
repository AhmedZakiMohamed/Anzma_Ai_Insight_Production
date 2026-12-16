"""Offline orchestration: parsed EBO response -> normalised records -> ingest 1.0 batches + technical retrieval evidence.

wire (parse) -> readings (internal types) -> normalize (mapping applied, drop-and-count) -> batch (Core envelopes) -> evidence.
Nothing here performs I/O: it takes already-received response data and returns batches that a LATER, separately approved step
may send. Every entry point requires an APPROVED mapping (exact content digest, approver Ahmed Zaki) and the declared evidence
origin and source code of that mapping, so a lab mapping can never be used for a live run or the other way round.

What stays unknown stays unknown: no default for a missing timestamp (the reading is dropped), for a State meaning (an unlisted
token is dropped as ``quality_unmapped``), for an alarm transition/priority vocabulary, or for which alarm timestamp is the event
time (an explicit ``AlarmTimePolicy`` is required).
"""
from __future__ import annotations

import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable, Iterable, Literal

from . import wire
from .batch import build_batches
from .evidence import RetrievalEvidence
from .history_recover import SOURCE_IDENTITY_NOTE, HistoryBinding
from .mapping import APPROVER, SiteMapping
from .normalize import NormalizeResult, normalize_alarms, normalize_history, normalize_values, retrieval_stamp, utc_z
from .readings import EwsAlarm


class PipelineError(ValueError):
    """The run cannot proceed. Messages never contain ids, values or vendor text."""


@dataclass(frozen=True)
class AlarmTimePolicy:
    """The unresolved decision 'which alarm timestamp is observed_at'. No default exists; the owner states it explicitly."""
    occurred_at_from: Literal["occurrence", "transition"]
    decided_by: str

    def __post_init__(self) -> None:
        if self.occurred_at_from not in ("occurrence", "transition"):
            raise PipelineError("occurred_at_from must be 'occurrence' or 'transition'")
        if self.decided_by != APPROVER:
            raise PipelineError(f"the alarm timestamp policy is decided by {APPROVER} alone")


@dataclass
class PipelineResult:
    batches: list[dict[str, Any]]
    evidence: RetrievalEvidence
    records: list[dict[str, Any]] = field(default_factory=list)
    dropped: Counter = field(default_factory=Counter)


def _gate(mapping: SiteMapping, origin: str, source_code: str) -> None:
    mapping.require_approved()                       # digest-bound approval by the sole approver
    mapping.require_origin(origin, source_code)      # lab and live never cross


def _evidence(operation: str, mapping: SiteMapping, retrieved_at: datetime) -> RetrievalEvidence:
    return RetrievalEvidence(operation=operation, origin=mapping.origin, source_code=mapping.source_code,
                             retrieved_at=retrieval_stamp(retrieved_at))


def _finish(ev: RetrievalEvidence, mapping: SiteMapping, norm: NormalizeResult, extra_drops: Counter, *, delivery_mode: str,
            sent_at: datetime, new_id: Callable[[], str]) -> PipelineResult:
    dropped = Counter(norm.dropped) + extra_drops
    ev.records_read = norm.read + sum(extra_drops.values())
    ev.records_mapped = len(norm.records)
    ev.dropped_by_reason = dropped
    batches = build_batches(norm.records, mapping, delivery_mode=delivery_mode, sent_at=sent_at, new_id=new_id) if norm.records else []
    return PipelineResult(batches, ev, list(norm.records), dropped)


def _shape(call: Callable[[], Any]) -> Any:
    try:
        return call()
    except wire.WireShapeError:
        raise PipelineError("the response does not have the verified shape; nothing was produced") from None


def process_values(response: Any, mapping: SiteMapping, *, origin: str, source_code: str, retrieved_at: datetime, sent_at: datetime,
                   requested_ids: Iterable[str] | None = None, delivery_mode: str = "LIVE",
                   new_id: Callable[[], str] = lambda: str(uuid.uuid4())) -> PipelineResult:
    _gate(mapping, origin, source_code)
    parsed = _shape(lambda: wire.parse_values(response))
    ev = _evidence("GetValues", mapping, retrieved_at)
    ev.pages_retrieved, ev.all_pages_retrieved = 1, True                 # GetValues has no paging; a statement about paging only
    ev.id_errors_by_code = Counter(code for _id, code in parsed.errors)
    extra: Counter = Counter()
    if requested_ids is not None:                                        # a requested id that came back neither as a value nor an error
        seen = {r.id for r in parsed.readings} | {i for i, _c in parsed.errors}
        extra["not_returned"] = len(set(requested_ids) - seen)
    norm = normalize_values(parsed.readings, mapping, retrieved_at=retrieved_at)
    return _finish(ev, mapping, norm, extra, delivery_mode=delivery_mode, sent_at=sent_at, new_id=new_id)


def process_history(response: Any, mapping: SiteMapping, *, requested_id: str, origin: str, source_code: str, retrieved_at: datetime,
                    sent_at: datetime, delivery_mode: str = "BACKFILL", binding: HistoryBinding | None = None,
                    requested_window: tuple[datetime, datetime] | None = None,
                    new_id: Callable[[], str] = lambda: str(uuid.uuid4())) -> PipelineResult:
    """Without ``binding`` the reply's ValueItemId must equal ``requested_id`` (unchanged). With a ``HistoryBinding`` (history id H ->
    ValueItemId V, hash-pinned recovery) the request must have been for exactly H and the reply must name exactly V; V is then the
    point looked up in the mapping, for the unit check and for every row. Nothing else is ever paired. ``requested_window`` is what
    was asked for; the reply's own TimeFrom/TimeTo are recorded separately as ``response_range``."""
    _gate(mapping, origin, source_code)
    if binding is not None and (binding.origin != origin or binding.source_code != source_code or requested_id != binding.history_id):
        raise PipelineError("the history binding does not match the declared origin, source code and requested item")
    parsed = _shape(lambda: wire.parse_history(response))
    point_id = requested_id if binding is None else binding.value_item_id
    if binding is not None:
        if parsed.value_item_id != binding.value_item_id:
            raise PipelineError("the history response does not name the recovered ValueItemId for the requested item")
    elif parsed.rows and parsed.value_item_id != requested_id:
        raise PipelineError("the history response is for a different item than the one requested")
    ev = _evidence("GetHistory", mapping, retrieved_at)
    ev.pages_retrieved = 1
    ev.more_data_reference_left = parsed.more_data_ref_present
    ev.pagination_contradiction = parsed.more_data_available is False and parsed.more_data_ref_present
    ev.all_pages_retrieved = parsed.more_data_available is False and not parsed.more_data_ref_present   # unknown or contradictory is NOT 'all'
    ev.reply_unit_reported = parsed.unit_reported
    if requested_window is not None:
        ev.window_start, ev.window_end = (utc_z(m) for m in requested_window)
    for moment, attr in ((parsed.time_from, "response_range_start"), (parsed.time_to, "response_range_end")):
        if moment is not None and moment.tzinfo is not None:
            setattr(ev, attr, utc_z(moment))
    retrieval_ref = None
    if binding is not None:
        ev.history_binding = {"recovery_sha256": binding.recovery_sha256, "source_identity_basis": binding.source_identity_basis,
                              "note": SOURCE_IDENTITY_NOTE}
        retrieval_ref = {"retrieval_history_item_id": binding.history_id, "retrieval_binding_sha256": binding.recovery_sha256}
    pm = mapping.point(point_id)
    extra: Counter = Counter()
    rows = parsed.rows
    if pm is not None and parsed.unit is not None and parsed.unit != pm.source_unit:
        extra["source_unit_mismatch"] = len(rows)                        # the mapping's declared unit is not what EBO reports
        rows = ()
    norm = normalize_history(rows, mapping, retrieved_at=retrieved_at, retrieval_ref=retrieval_ref)
    return _finish(ev, mapping, norm, extra, delivery_mode=delivery_mode, sent_at=sent_at, new_id=new_id)


def process_alarms(response: Any, mapping: SiteMapping, *, policy: AlarmTimePolicy, window_start: datetime, window_end: datetime,
                   origin: str, source_code: str, retrieved_at: datetime, sent_at: datetime, delivery_mode: str = "BACKFILL",
                   new_id: Callable[[], str] = lambda: str(uuid.uuid4())) -> PipelineResult:
    """The WSDL cannot bound alarms by time, so the window is applied here, on the chosen event time; an event outside it is
    dropped and counted. An event with no usable time is left to ``normalize`` (timestamp_unavailable / timestamp_zone_unknown)."""
    _gate(mapping, origin, source_code)
    if any(m.tzinfo is None or m.utcoffset() != timedelta(0) for m in (window_start, window_end)) or window_end <= window_start:
        raise PipelineError("the alarm window must be a timezone-aware UTC interval")
    parsed = _shape(lambda: wire.parse_alarms(response, occurred_at_from=policy.occurred_at_from))
    ev = _evidence("GetAlarmEvents", mapping, retrieved_at)
    ev.window_start, ev.window_end = utc_z(window_start), utc_z(window_end)
    ev.pages_retrieved = 1
    ev.more_data_reference_left = parsed.more_data_ref_present
    ev.all_pages_retrieved = parsed.more_data_available is False
    kept: list[EwsAlarm] = []
    extra: Counter = Counter()
    for a in parsed.alarms:
        if a.occurred_at is not None and a.occurred_at.tzinfo is not None and not window_start <= a.occurred_at <= window_end:
            extra["outside_window"] += 1
        else:
            kept.append(a)
    norm = normalize_alarms(kept, mapping, retrieved_at=retrieved_at)
    return _finish(ev, mapping, norm, extra, delivery_mode=delivery_mode, sent_at=sent_at, new_id=new_id)
