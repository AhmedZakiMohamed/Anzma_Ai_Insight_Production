"""Timestamp formatting shared by every adapter. Moved unchanged from the EBO connector."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Mapping


def utc_z(moment: datetime) -> str:
    """RFC 3339 UTC with a trailing Z; whole seconds, or up to six fractional digits when present."""
    text = moment.astimezone(timezone.utc).replace(tzinfo=None).isoformat(timespec="microseconds" if moment.microsecond else "seconds")
    return text + "Z"


def retrieval_stamp(retrieved_at: datetime) -> str:
    if retrieved_at.tzinfo is None:
        raise ValueError("retrieved_at must be timezone-aware")
    return utc_z(retrieved_at)


def event_record(*, source_event_id: str, asset_external_id: str, event_type: str, observed_at: str, severity: str,
                 details: Mapping[str, Any], source_metadata: Mapping[str, Any]) -> dict[str, Any]:
    """One ingest 1.0 ``event`` record. Pure construction: the adapter has already validated and mapped every field, and
    ``observed_at`` is an already formatted UTC stamp. Key order is part of the frozen baseline."""
    return {"record_type": "event", "source_event_id": source_event_id, "asset": {"external_id": asset_external_id},
            "event_type": event_type, "observed_at": observed_at, "severity": severity, "details": details,
            "source_metadata": source_metadata}
