"""Telemetry normalisation shared by every adapter: a source reading + an APPROVED Site Mapping -> an ingest 1.0 ``telemetry`` record.

Moved unchanged from the EBO connector (the golden baseline guards it). Pure: no I/O, no clock.
Drop-and-count: a reading that cannot be sent with full evidence is dropped and counted under a fixed reason; nothing is defaulted,
repaired or inferred.
  * only ids listed in the approved mapping pass (exact match), else ``unmapped``;
  * the value must be a finite number (bool is not a number), else ``value_not_numeric``;
  * ``observed_at`` is the SOURCE's own sample time converted to UTC. No time (``timestamp_unavailable``) or a time with no zone
    (``timestamp_zone_unknown``) means the reading is not sent: the retrieval time is never substituted (it is kept separately as
    ``retrieved_at`` in ``source_metadata``);
  * quality comes only from an explicit ``quality_rules`` entry for the source's state token; an unlisted token is
    ``quality_unmapped`` (never GOOD).
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Iterable, Mapping

from .records import retrieval_stamp, utc_z
from .units import finite


@dataclass(frozen=True)
class SourceReading:
    """Protocol-neutral reading handed to the engine. ``state`` is the adapter's token for the source's status (mapped to a
    quality ONLY by the approved mapping); ``sample_time`` is the source's own time or None."""
    point_id: str
    value: Any
    state: str | None = None
    sample_time: datetime | None = None


@dataclass
class NormalizeResult:
    records: list[dict[str, Any]] = field(default_factory=list)
    dropped: Counter = field(default_factory=Counter)
    read: int = 0


def source_time(moment: datetime | None) -> tuple[str | None, str | None]:
    """(observed_at, drop_reason)."""
    if moment is None:
        return None, "timestamp_unavailable"
    if not isinstance(moment, datetime) or moment.tzinfo is None or moment.utcoffset() is None:
        return None, "timestamp_zone_unknown"
    return utc_z(moment), None


def add_telemetry(mapping: Any, item_id: str, value: Any, state: str | None, moment: datetime | None, retrieved: str,
                  result: NormalizeResult, extra: Mapping[str, Any]) -> None:
    result.read += 1
    pm = mapping.point(item_id)
    if pm is None:
        result.dropped["unmapped"] += 1
        return
    if not finite(value):
        result.dropped["value_not_numeric"] += 1
        return
    observed, reason = source_time(moment)
    if reason:
        result.dropped[reason] += 1
        return
    quality = pm.quality_rules.get(state) if state is not None else None
    if quality is None:
        result.dropped["quality_unmapped"] += 1
        return
    converted = pm.convert(float(value))
    if not finite(converted):
        result.dropped["value_not_numeric"] += 1
        return
    result.records.append({
        "record_type": "telemetry", "asset": {"external_id": pm.asset_external_id}, "metric_code": pm.metric_code,
        "value": converted, "unit": pm.unit, "observed_at": observed, "quality": quality,
        "source_metadata": {"point_id": item_id, "source_unit": pm.source_unit, "conversion": pm.conversion,
                            "evidence_origin": mapping.origin, "mapping_digest": mapping.digest,
                            "retrieved_at": retrieved, **extra}})


def normalize_readings(readings: Iterable[SourceReading], mapping: Any, *, retrieved_at: datetime,
                       read_kind: str = "current_value") -> NormalizeResult:
    stamp, result = retrieval_stamp(retrieved_at), NormalizeResult()
    for r in readings:
        add_telemetry(mapping, r.point_id, r.value, r.state, r.sample_time, stamp, result, {"read_kind": read_kind})
    return result
