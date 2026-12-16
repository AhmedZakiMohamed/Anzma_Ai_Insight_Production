"""Ingest 1.0 batch envelopes from normalised records. Same wire format and endpoint as every other connector; nothing is sent here.

The chunking, approval gate and envelope are the shared engine's (``connectors.engine.batch.build_batches``); this module only
supplies EBO's connector identity. Public names and signatures are unchanged.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Callable, Sequence

from .connector import MANIFEST
from .mapping import SiteMapping
from connectors.engine import batch as _engine
from connectors.engine.batch import CONTRACT_VERSION, DELIVERY_MODES, MAX_RECORDS_PER_BATCH, envelope  # noqa: F401


def build_batches(records: Sequence[dict[str, Any]], mapping: SiteMapping, *, delivery_mode: str, sent_at: datetime,
                  new_id: Callable[[], str] = lambda: str(uuid.uuid4())) -> list[dict[str, Any]]:
    """Chunks of at most MAX_RECORDS_PER_BATCH. Requires an APPROVED mapping: an unapproved one cannot produce a sendable batch."""
    return _engine.build_batches(records, mapping, connector_id=MANIFEST.id, connector_version=MANIFEST.version,
                                 delivery_mode=delivery_mode, sent_at=sent_at, new_id=new_id, max_records=MAX_RECORDS_PER_BATCH)
