"""The Core ingestion 1.0 batch envelope, built in ONE place for every adapter. Nothing is sent here and the contract is unchanged."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Callable, Mapping, Sequence

from .records import retrieval_stamp

CONTRACT_VERSION = "1.0"
DELIVERY_MODES = ("LIVE", "BACKFILL")


def envelope(*, batch_id: str, sent_at: str, source: Mapping[str, Any], building_code: str, delivery_mode: str,
             records: Sequence[Any]) -> dict[str, Any]:
    """One ingest 1.0 batch. ``sent_at`` is an already formatted UTC stamp; the adapter chooses its precision."""
    return {"contract_version": CONTRACT_VERSION, "batch_id": batch_id, "sent_at": sent_at, "source": dict(source),
            "building_code": building_code, "delivery_mode": delivery_mode, "records": list(records)}


MAX_RECORDS_PER_BATCH = 1000  # well under Core's 5000-record and 5 MiB limits


def build_batches(records: Sequence[Any], mapping: Any, *, connector_id: str, connector_version: str, delivery_mode: str,
                  sent_at: datetime, new_id: Callable[[], str] = lambda: str(uuid.uuid4()),
                  max_records: int = MAX_RECORDS_PER_BATCH) -> list[dict[str, Any]]:
    """Chunks of at most ``max_records``. Requires an APPROVED mapping: an unapproved one cannot produce a sendable batch."""
    mapping.require_approved()
    if delivery_mode not in DELIVERY_MODES:
        raise ValueError("delivery_mode must be LIVE or BACKFILL")
    stamp = retrieval_stamp(sent_at)
    source = {"source_code": mapping.source_code, "connector": {"name": connector_id, "version": connector_version}}
    return [envelope(batch_id=new_id(), sent_at=stamp, source=source, building_code=mapping.building_code,
                     delivery_mode=delivery_mode, records=records[i:i + max_records])
            for i in range(0, len(records), max_records)]
