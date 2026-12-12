"""The Ingestion box implementation (private). The request flows are the former handlers of ``app/main.py`` and
``app/services/ingestion.py``, moved with their SQL and commit points unchanged."""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from time import perf_counter
from typing import Any
from uuid import UUID

from app.boxes.db.api import OPERATIONAL_ERRORS, ConnectionProvider, DbUnavailable, json_param
from app.boxes.ingestion.api import AdmissionLimiter, BatchOutcome
from app.boxes.ingestion.errors import EventConflict, EventInvalid, EventUnavailable, IngestionError
from app.boxes.ingestion.impl import batches

logger = logging.getLogger("anzma.ingestion")
DB_ERRORS = (*OPERATIONAL_ERRORS, DbUnavailable)
_SCHEMA_MISSING = "Apply database migrations 006–008 before using Core ingestion."


def schema_ready(cur) -> bool:
    cur.execute("""SELECT to_regclass('public.data_sources') AS sources,
                          to_regclass('public.v_unmapped_external_assets') AS unmapped""")
    row = cur.fetchone()
    return row["sources"] is not None and row["unmapped"] is not None


class IngestionImpl:
    def __init__(self, db: ConnectionProvider, limiter: AdmissionLimiter, contract_version: str):
        self.db = db
        self.limiter = limiter
        self._version = contract_version

    def ingest_batch(self, authorization: str | None, body: dict[str, Any], *, batch_id: str) -> BatchOutcome:
        try:
            conn = self.db.connection()
            try:
                with conn.cursor() as cur:
                    if not schema_ready(cur):
                        raise IngestionError(503, "INGESTION_SCHEMA_NOT_APPLIED", _SCHEMA_MISSING,
                                             retryable=False, batch_id=batch_id)
                    source = batches.authenticate(cur, authorization)
                    conn.commit()  # preserve successful credential use independently of later request admission
                    key_prefix = batches.parse_key_prefix((authorization or "")[7:].strip())
                    retry_after = self.limiter.retry_after(key_prefix or "")
                    if retry_after is not None:
                        raise IngestionError(
                            429, "RATE_LIMITED", "Ingestion rate limit exceeded; retry after the indicated delay.",
                            retryable=True, retry_after=retry_after)
                    try:
                        result, replay = batches.process_batch(cur, source, body, datetime.now(timezone.utc))
                    except IngestionError:
                        conn.commit()  # retain last_used_at for a valid credential; no fact rows are written on envelope errors
                        raise
                    conn.commit()
                    return BatchOutcome(result, replay)
            finally:
                conn.close()
        except DB_ERRORS as exc:
            logger.warning("ingestion database unavailable: %s", type(exc).__name__)
            raise IngestionError(503, "SERVICE_UNAVAILABLE", "Database is unavailable; retry the same batch_id.",
                                 retryable=True, batch_id=batch_id) from exc

    def authenticate_key(self, authorization: str | None) -> None:
        try:
            conn = self.db.connection()
            try:
                with conn.cursor() as cur:
                    if not schema_ready(cur):
                        raise IngestionError(503, "INGESTION_SCHEMA_NOT_APPLIED", _SCHEMA_MISSING, retryable=False)
                    batches.authenticate(cur, authorization)  # no commit: last_used_at is rolled back on close
            finally:
                conn.close()
        except DB_ERRORS as exc:
            logger.warning("ingestion key check unavailable: %s", type(exc).__name__)
            raise IngestionError(503, "SERVICE_UNAVAILABLE", "Database is unavailable; retry the same batch_id.",
                                 retryable=True) from exc

    def get_batch(self, authorization: str | None, batch_id: str) -> dict[str, Any]:
        try:
            try:
                batch_uuid = str(UUID(batch_id))
            except (ValueError, TypeError, AttributeError):
                raise IngestionError(422, "SCHEMA_INVALID", "batch_id must be a UUID.", batch_id=batch_id)
            with self.db.connection() as conn:
                with conn.cursor() as cur:
                    if not schema_ready(cur):
                        raise IngestionError(503, "INGESTION_SCHEMA_NOT_APPLIED", _SCHEMA_MISSING,
                                             retryable=False, batch_id=batch_id)
                    source = batches.authenticate(cur, authorization)
                    cur.execute("""SELECT response_payload FROM ingestion_batches
                                   WHERE source_id=%s AND batch_id=%s""", (source["source_id"], batch_uuid))
                    row = cur.fetchone()
                    if not row:
                        raise IngestionError(404, "BATCH_NOT_FOUND", "Batch was not found for this source.",
                                             batch_id=str(batch_uuid))
                    result = dict(row["response_payload"])
                    cur.execute("""SELECT record_index,record_type,reason_code,message,payload,external_id
                                   FROM ingestion_rejections WHERE ingestion_batch_id=
                                   (SELECT ingestion_batch_id FROM ingestion_batches WHERE source_id=%s AND batch_id=%s)
                                   ORDER BY record_index""", (source["source_id"], batch_uuid))
                    result["rejected"] = [{"index": item["record_index"], "record_type": item["record_type"],
                                           "reason_code": item["reason_code"], "message": item["message"],
                                           "payload": item["payload"], "external_id": item["external_id"]}
                                          for item in cur.fetchall()]
                    result["rejected_truncated"] = False
                    conn.commit()
                    return result
        except DB_ERRORS as exc:
            logger.warning("ingestion batch lookup unavailable: %s", type(exc).__name__)
            raise IngestionError(503, "SERVICE_UNAVAILABLE", "Database is unavailable.", retryable=True,
                                 batch_id=batch_id) from exc

    def create_event(self, *, asset_id: int, event_type: str, ts: datetime, severity: str,
                     details: dict[str, Any] | None) -> dict[str, Any]:
        name = event_type.lower()
        try:
            with self.db.connection() as conn:
                with conn.cursor() as cur:
                    cur.execute("""SELECT a.asset_id, t.event_type_id,
                                          EXISTS (SELECT 1 FROM event_type_system_compat c
                                                  WHERE c.event_type_id = t.event_type_id
                                                    AND c.system_type_id = a.system_type_id) AS allowed
                                   FROM assets a LEFT JOIN event_types t ON t.name = %s
                                   WHERE a.asset_id = %s""", (name, asset_id))
                    row = cur.fetchone()
                    if row is None:
                        raise EventInvalid(f"Unknown asset_id {asset_id}.")
                    if row["event_type_id"] is None:
                        raise EventInvalid(f"Unknown event_type '{name}'.")
                    if not row["allowed"]:
                        raise EventInvalid(f"event_type '{name}' is not allowed for this asset's system.")
                    cur.execute("SELECT to_regclass('public.uq_event_legacy_natural_key') IS NOT NULL AS partial_key")
                    has_partial_key = cur.fetchone()["partial_key"]
                    conflict_target = ("ON CONFLICT (asset_id, event_type_id, ts) WHERE source_event_id IS NULL DO NOTHING"
                                       if has_partial_key else
                                       "ON CONFLICT (asset_id, event_type_id, ts) DO NOTHING")
                    cur.execute(f"""INSERT INTO event_records (asset_id, event_type_id, ts, severity, details)
                                   VALUES (%s,%s,%s,%s,%s)
                                   {conflict_target}
                                   RETURNING event_id""",
                                (asset_id, row["event_type_id"], ts, severity.lower(),
                                 json_param(cur, details) if details is not None else None))
                    created = cur.fetchone()
                    if created is None:
                        raise EventConflict("This event already exists (same asset, event_type and ts).")
                    conn.commit()
                    return {"id": created["event_id"], "asset_id": asset_id, "event_type": name,
                            "ts": ts.isoformat().replace("+00:00", "Z"), "severity": severity}
        except DB_ERRORS as exc:
            logger.warning("event database error: %s", type(exc).__name__)  # driver text can carry credentials
            raise EventUnavailable("Database unavailable") from exc

    def health(self) -> dict:
        """Never raises; plain data; the message names the failure type only. Checks the ingestion schema (006-008)."""
        start = perf_counter()
        try:
            conn = self.db.connection(connect_timeout=2)
            try:
                with conn.cursor() as cur:
                    ready = schema_ready(cur)
            finally:
                conn.close()
            check = {"name": "schema", "ok": ready, "latency_ms": round((perf_counter() - start) * 1000, 1),
                     "message": "ingestion schema applied" if ready else "migrations 006-008 not applied"}
        except Exception as exc:
            check = {"name": "schema", "ok": False, "latency_ms": None, "message": type(exc).__name__}
        return {"box": "ingestion", "status": "ok" if check["ok"] else "down", "contract_version": self._version,
                "checks": [check]}
