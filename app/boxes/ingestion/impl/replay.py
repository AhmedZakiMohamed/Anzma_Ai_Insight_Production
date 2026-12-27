"""Replay of records refused as ASSET_UNRESOLVED whose external id is linked now: the normal checks, a new batch of the same
source, at most ``batches.MAX_RECORDS`` records per call, in one transaction.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from app.boxes.db import api as db_api
from app.boxes.db.api import INTEGRITY_ERRORS, OPERATIONAL_ERRORS, ConnectionProvider, DbUnavailable
from app.boxes.ingestion.errors import IngestionError
from app.boxes.ingestion.impl import batches

logger = logging.getLogger("anzma.ingestion")


def _may_hold_test_data_bound_for_live(cur, source_id: int, accept_test_data: bool) -> bool:
    """Records carry no test marker, so a source with a test-data discovery run is replayed only as test data may create assets."""
    return db_api.source_has_run(cur, source_id, True) and (
        not accept_test_data or db_api.live_discovery_run_exists(cur) or db_api.has_links(cur, "discovery"))


def replay_unresolved(db: ConnectionProvider, source_code: str, *, accept_test_data: bool) -> dict:
    counts = {"accepted": 0, "duplicate": 0, "rejected": 0}
    try:
        conn = db.connection()
        try:   # closing without the commit rolls everything back
            with conn.cursor() as cur:
                if not db_api.replay_schema_ready(cur):
                    raise IngestionError(503, "REPLAY_SCHEMA_NOT_APPLIED", "Apply database migrations up to 035.")
                source = db_api.lock_replay_source(cur, source_code)
                if source is None:
                    raise IngestionError(404, "SOURCE_NOT_FOUND", "Source was not found.")
                if source["status"] in {"DISABLED", "ERROR"}:
                    raise IngestionError(403, "SOURCE_DISABLED", "This source is disabled.")
                source["scopes"] = db_api.active_source_scopes(cur, source["source_id"])
                kinds = [kind for kind, scope in batches.SCOPES.items() if scope in source["scopes"]]   # the others wait
                if _may_hold_test_data_bound_for_live(cur, source["source_id"], accept_test_data):
                    kinds = []
                pending = db_api.pending_replay(cur, source["source_id"], source["building_id"], kinds,
                                                batches.MAX_RECORDS) if kinds else []
                if pending:
                    batch_pk, batch_id, counts = batches.replay_batch(
                        cur, source, [(p["payload"], p["first_received_at"]) for p in pending], datetime.now(timezone.utc))
                    db_api.mark_replayed(cur, [i for p in pending for i in p["rejection_ids"]], batch_pk)
            conn.commit()
        finally:
            conn.close()
    except INTEGRITY_ERRORS as exc:
        logger.warning("replay conflict: %s", type(exc).__name__)
        raise IngestionError(409, "REPLAY_CONFLICT", "The data changed during the replay; run it again.", retryable=True) from None
    except (*OPERATIONAL_ERRORS, DbUnavailable) as exc:   # includes the lock timeout
        logger.warning("replay database error: %s", type(exc).__name__)
        raise IngestionError(503, "SERVICE_UNAVAILABLE", "Database is unavailable; run the replay again.", retryable=True) from None
    if counts["rejected"]:   # no payload: the records are read in ingestion_rejections by this batch id
        logger.warning("replay of source %s refused %d record(s), batch %s", source_code, counts["rejected"], batch_id)
    return {"source_code": source_code, **counts}
