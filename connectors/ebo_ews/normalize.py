"""Pure normalisation of EBO readings into Core ingest 1.0 records. No I/O, no clock.

Drop-and-count: a reading that cannot be sent with full evidence is dropped and counted under a fixed reason; nothing is
defaulted, repaired or inferred.
  * only ids listed in the approved site mapping pass (exact match); anything else is ``unmapped``;
  * ``observed_at`` is EBO's own sample time, converted to UTC. If EBO supplied none (``timestamp_unavailable``) or the time
    has no zone (``timestamp_zone_unknown``) the reading is NOT sent: the connector's retrieval time is never substituted.
    ``retrieved_at`` is recorded separately as technical retrieval evidence (it also appears in ``source_metadata``);
  * quality comes only from an explicit ``quality_rules`` entry; an unlisted state is ``quality_unmapped`` (never GOOD);
  * values must be finite numbers (bool is not a number) and are converted through the declared conversion.
"""
from __future__ import annotations

import hashlib
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable

from connectors.engine.records import event_record, retrieval_stamp, utc_z  # noqa: F401  (re-exported for existing callers)
from connectors.engine.telemetry import NormalizeResult, add_telemetry, source_time  # noqa: F401
from .mapping import SiteMapping, finite
from .readings import EwsAlarm, EwsHistoryRow, EwsReading

MAX_MESSAGE = 500


def _time(moment: datetime | None) -> tuple[str | None, str | None]:
    return source_time(moment)


def _telemetry(mapping: SiteMapping, item_id: str, value: Any, state: str | None, moment: datetime | None,
               retrieved: str, result: NormalizeResult, extra: dict[str, Any]) -> None:
    add_telemetry(mapping, item_id, value, state, moment, retrieved, result, extra)   # the shared engine rule


def normalize_values(readings: Iterable[EwsReading], mapping: SiteMapping, *, retrieved_at: datetime) -> NormalizeResult:
    stamp, result = retrieval_stamp(retrieved_at), NormalizeResult()
    for r in readings:
        _telemetry(mapping, r.id, r.value, r.state, r.sample_time, stamp, result, {"read_kind": "current_value"})
    return result


def normalize_history(rows: Iterable[EwsHistoryRow], mapping: SiteMapping, *, retrieved_at: datetime,
                      retrieval_ref: dict[str, Any] | None = None) -> NormalizeResult:
    stamp, result = retrieval_stamp(retrieved_at), NormalizeResult()
    for r in rows:
        _telemetry(mapping, r.id, r.value, r.state, r.sample_time, stamp, result, {"read_kind": "history", **(retrieval_ref or {})})
    return result


def alarm_event_id(source_code: str, alarm: EwsAlarm, observed_at: str) -> str:
    """EBO's own occurrence id when stable and short enough; otherwise a deterministic digest, identical across retries."""
    if alarm.alarm_id and len(alarm.alarm_id) <= 128 and alarm.alarm_id == alarm.alarm_id.strip():
        return alarm.alarm_id
    blob = "\x1f".join((source_code, alarm.source_id, alarm.transition or "", observed_at)).encode("utf-8")
    return "ebo-" + hashlib.sha256(blob).hexdigest()[:48]


def normalize_alarms(alarms: Iterable[EwsAlarm], mapping: SiteMapping, *, retrieved_at: datetime) -> NormalizeResult:
    stamp, result = retrieval_stamp(retrieved_at), NormalizeResult()
    for a in alarms:
        result.read += 1
        am = mapping.alarm_source(a.source_id)
        if am is None:
            result.dropped["unmapped"] += 1
            continue
        event_type = am.transition_map.get(a.transition) if a.transition is not None else None
        if event_type is None:
            result.dropped["transition_unmapped"] += 1
            continue
        severity = am.severity_map.get(a.priority) if a.priority is not None else None
        if severity is None:
            result.dropped["severity_unmapped"] += 1
            continue
        observed, reason = _time(a.occurred_at)
        if reason:
            result.dropped[reason] += 1
            continue
        details: dict[str, Any] = {}
        meta: dict[str, Any] = {"alarm_source_id": a.source_id, "evidence_origin": mapping.origin,
                                "mapping_digest": mapping.digest, "retrieved_at": stamp}
        if a.text:
            details["message"] = a.text[:MAX_MESSAGE]
            if len(a.text) > MAX_MESSAGE:
                meta["message_truncated"] = True
        result.records.append(event_record(
            source_event_id=alarm_event_id(mapping.source_code, a, observed), asset_external_id=am.asset_external_id,
            event_type=event_type, observed_at=observed, severity=severity, details=details, source_metadata=meta))
    return result
