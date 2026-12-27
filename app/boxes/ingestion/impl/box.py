"""The Ingestion box implementation (private). The request flows are the former handlers of ``app/main.py`` and
``app/services/ingestion.py``, moved with their SQL and commit points unchanged."""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from time import perf_counter
from typing import Any
from uuid import UUID

from app.boxes.db import api as db_api
from app.boxes.db.api import OPERATIONAL_ERRORS, ConnectionProvider, DbUnavailable, json_param
from app.boxes.ingestion.api import AdmissionLimiter, BatchOutcome, InventoryOutcome, ManifestOutcome
from app.boxes.ingestion.errors import EventConflict, EventInvalid, EventUnavailable, IngestionError
from app.boxes.ingestion.impl import asset_sync, batches, connector_status, inventory, manifests, replay
from app.boxes.ingestion.impl.connections import ConnectionsMixin

logger = logging.getLogger("anzma.ingestion")
DB_ERRORS = (*OPERATIONAL_ERRORS, DbUnavailable)
INVENTORY_SCOPE = "ingest:inventory"
MANIFEST_SCOPE = "ingest:manifest"
_SCHEMA_MISSING = "Apply database migrations 006–008 before using Core ingestion."


def schema_ready(cur) -> bool:
    cur.execute("""SELECT to_regclass('public.data_sources') AS sources,
                          to_regclass('public.v_unmapped_external_assets') AS unmapped""")
    row = cur.fetchone()
    return row["sources"] is not None and row["unmapped"] is not None


def _inventory_result(row: dict[str, Any], *, issues: bool = False) -> dict[str, Any]:
    """The wire view of a stored snapshot: coverage, scope, origin and authority, always stated explicitly. Local and
    site-wide coverage are separate keys; counts only (no asset, evidence or id content)."""
    generated = row["generated_at"]
    out = {"snapshot_id": row["snapshot_id"], "content_hash": row["content_hash"], "evidence_origin": row["evidence_origin"],
           "scope": row["scope"], "complete": row["complete"],
           "coverage": {"local": row["local_coverage"], "site": row["site_coverage"]},
           "generated_at": generated.isoformat().replace("+00:00", "Z") if hasattr(generated, "isoformat") else generated,
           "authority": row["authority"], "authority_reason": row["authority_reason"],
           "evidence_digest": row.get("evidence_digest")}
    if "asset_count" in row:
        out["asset_count"], out["point_count"] = row["asset_count"], row["point_count"]
    else:
        out["asset_count"], out["point_count"] = len(row["assets"]), len(row["points"])
    if issues:
        out["blocking_issues"] = row["issues"]
    elif "issues" in row:
        out["blocking_issues"] = [{"kind": k, "code": c, "count": n} for k, c, n in row["issues"]]
    return out


def _store_snapshot(conn, cur, source_id: int, snap: inventory.ValidSnapshot) -> InventoryOutcome:
    """The one write path of an inventory snapshot (HTTP submit and the trusted store): lock, replay check, promotion, insert, commit."""
    db_api.lock_inventory_source(cur, source_id)
    stored = db_api.find_inventory_snapshot(cur, source_id, snap.snapshot_id)
    if stored is not None:
        if stored["content_hash"] != snap.content_hash:
            raise IngestionError(409, "SNAPSHOT_ID_REUSED", "This snapshot_id was already stored with different content.")
        conn.rollback()
        return InventoryOutcome(_inventory_result(stored), True)
    current = db_api.authoritative_generated_at(cur, source_id, snap.evidence_origin, snap.scope) \
        if snap.scope == "local_server" else None
    decision = inventory.promotion_decision(snap, current_authoritative_generated_at=current)
    row = {"snapshot_id": snap.snapshot_id, "contract_version": snap.contract_version, "connector_id": snap.connector_id,
           "connector_version": snap.connector_version, "generated_at": snap.generated_at,
           "evidence_origin": snap.evidence_origin, "scope": snap.scope, "complete": snap.complete,
           "local_coverage": snap.local_coverage, "site_coverage": snap.site_coverage,
           "content_hash": snap.content_hash, "evidence_digest": snap.evidence_digest,
           "issues": snap.issues, "assets": snap.assets, "points": snap.points}
    pk = db_api.insert_inventory_snapshot(
        cur, source_id, row, authority="authoritative_local" if decision.authoritative else "observed",
        authority_reason=decision.reason)
    if decision.authoritative:
        db_api.set_inventory_authority(cur, source_id, snap.evidence_origin, snap.scope, pk)
    conn.commit()
    return InventoryOutcome(_inventory_result(
        {**row, "authority": "authoritative_local" if decision.authoritative else "observed",
         "authority_reason": decision.reason}), False)


class IngestionImpl(ConnectionsMixin):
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

    def _inventory_source(self, cur, authorization: str | None) -> dict[str, Any]:
        if not db_api.inventory_schema_ready(cur):
            raise IngestionError(503, "INVENTORY_SCHEMA_NOT_APPLIED", "Apply database migration 025 before using Core inventory.",
                                 retryable=False)
        source = batches.authenticate(cur, authorization)
        if INVENTORY_SCOPE not in (source.get("scopes") or []):
            raise IngestionError(403, "SCOPE_DENIED", "This credential is not allowed to submit inventory snapshots.")
        return source

    def submit_inventory_snapshot(self, authorization: str | None, body: dict[str, Any]) -> InventoryOutcome:
        try:
            conn = self.db.connection()
            try:
                with conn.cursor() as cur:
                    source = self._inventory_source(cur, authorization)
                    conn.commit()  # keep last_used_at for a valid credential, as ingest_batch does
                    key_prefix = batches.parse_key_prefix((authorization or "")[7:].strip())
                    retry_after = self.limiter.retry_after(key_prefix or "")
                    if retry_after is not None:
                        raise IngestionError(429, "RATE_LIMITED", "Ingestion rate limit exceeded; retry after the indicated delay.",
                                             retryable=True, retry_after=retry_after)
                    try:
                        snap = inventory.validate_snapshot(body, source_code=source["source_code"])
                    except inventory.InventoryRejected as exc:
                        raise IngestionError(422, exc.code, exc.message) from None
                    return _store_snapshot(conn, cur, source["source_id"], snap)
            finally:
                conn.close()
        except DB_ERRORS as exc:
            logger.warning("inventory database unavailable: %s", type(exc).__name__)
            raise IngestionError(503, "SERVICE_UNAVAILABLE", "Database is unavailable; retry the same snapshot.",
                                 retryable=True) from exc

    def inventory_state(self, authorization: str | None) -> dict[str, Any]:
        try:
            with self.db.connection() as conn:
                with conn.cursor() as cur:
                    source = self._inventory_source(cur, authorization)
                    state = db_api.inventory_state(cur, source["source_id"])
                    conn.commit()
                    return {"source_code": source["source_code"],
                            "origins": {o: {"latest": _inventory_result(v["latest"], issues=True) if v["latest"] else None,
                                            "authoritative_local_server": _inventory_result(v["authoritative_local_server"])
                                            if v["authoritative_local_server"] else None}
                                        for o, v in state.items()}}
        except DB_ERRORS as exc:
            logger.warning("inventory database unavailable: %s", type(exc).__name__)
            raise IngestionError(503, "SERVICE_UNAVAILABLE", "Database is unavailable.", retryable=True) from exc

    def register_manifest(self, authorization: str | None, body: dict[str, Any]) -> ManifestOutcome:
        try:
            conn = self.db.connection()
            try:
                with conn.cursor() as cur:
                    if not db_api.manifests_schema_ready(cur):
                        raise IngestionError(503, "MANIFEST_SCHEMA_NOT_APPLIED", "Apply database migration 026 before registering manifests.",
                                             retryable=False)
                    source = batches.authenticate(cur, authorization)
                    if MANIFEST_SCOPE not in (source.get("scopes") or []):
                        raise IngestionError(403, "SCOPE_DENIED", "This credential is not allowed to register connector manifests.")
                    conn.commit()  # keep last_used_at for a valid credential, as ingest_batch does
                    key_prefix = batches.parse_key_prefix((authorization or "")[7:].strip())
                    retry_after = self.limiter.retry_after(key_prefix or "")
                    if retry_after is not None:
                        raise IngestionError(429, "RATE_LIMITED", "Ingestion rate limit exceeded; retry after the indicated delay.",
                                             retryable=True, retry_after=retry_after)
                    row, replay = manifests.register(cur, body, source["source_id"])
                    conn.commit()
                    return ManifestOutcome(manifests.view(row), replay)
            finally:
                conn.close()
        except DB_ERRORS as exc:
            logger.warning("manifest database unavailable: %s", type(exc).__name__)
            raise IngestionError(503, "SERVICE_UNAVAILABLE", "Database is unavailable; retry the same manifest.",
                                 retryable=True) from exc

    def list_manifests(self) -> list[dict[str, Any]]:
        try:
            with self.db.connection() as conn:
                with conn.cursor() as cur:
                    self._manifests_ready(cur)
                    return [manifests.view(row) for row in db_api.list_manifest_rows(cur)]
        except DB_ERRORS as exc:
            logger.warning("manifest database unavailable: %s", type(exc).__name__)
            raise IngestionError(503, "SERVICE_UNAVAILABLE", "Database is unavailable.", retryable=True) from exc

    def get_manifest(self, adapter_id: str, version: str | None = None) -> dict[str, Any]:
        try:
            with self.db.connection() as conn:
                with conn.cursor() as cur:
                    self._manifests_ready(cur)
                    row = db_api.get_manifest_row(cur, adapter_id, version)
                    if row is None:
                        raise IngestionError(404, "MANIFEST_NOT_REGISTERED",
                                             "No manifest is registered for this adapter; run the manifest registration.")
                    return manifests.view(row)
        except DB_ERRORS as exc:
            logger.warning("manifest database unavailable: %s", type(exc).__name__)
            raise IngestionError(503, "SERVICE_UNAVAILABLE", "Database is unavailable.", retryable=True) from exc

    @staticmethod
    def _manifests_ready(cur) -> None:
        if not db_api.manifests_schema_ready(cur):
            raise IngestionError(503, "MANIFEST_SCHEMA_NOT_APPLIED", "Apply database migration 026 before using connector manifests.",
                                 retryable=False)

    def source_status(self, *, building_ids, source_code: str | None = None) -> list[dict[str, Any]]:
        try:
            with self.db.connection() as conn:
                with conn.cursor() as cur:
                    return connector_status.source_status(cur, building_ids, source_code)
        except DB_ERRORS as exc:
            logger.warning("connector status database unavailable: %s", type(exc).__name__)
            raise IngestionError(503, "SERVICE_UNAVAILABLE", "Database is unavailable.", retryable=True) from exc

    def mapping_review(self, source_code: str, *, building_ids, evidence_origin: str = "live_customer_site",
                       status: str = "all", limit: int = 100, offset: int = 0) -> dict[str, Any]:
        try:
            with self.db.connection() as conn:
                with conn.cursor() as cur:
                    return connector_status.mapping_review(cur, source_code, building_ids, evidence_origin, status, limit, offset)
        except DB_ERRORS as exc:
            logger.warning("mapping review database unavailable: %s", type(exc).__name__)
            raise IngestionError(503, "SERVICE_UNAVAILABLE", "Database is unavailable.", retryable=True) from exc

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


class AssetSyncImpl:
    def __init__(self, db: ConnectionProvider):
        self.db = db

    def sync_assets(self, source_code, devices, *, test_data, user_id=None) -> dict:
        return asset_sync.sync_assets(self.db, source_code, devices, test_data=test_data, user_id=user_id)

    def replay_unresolved(self, source_code, *, accept_test_data) -> dict:
        return replay.replay_unresolved(self.db, source_code, accept_test_data=accept_test_data)


class TrustedInventoryImpl:
    """Same validator and write path as ``IngestionImpl.submit_inventory_snapshot``, without a source key: the caller is trusted in-process code."""

    def __init__(self, db: ConnectionProvider):
        self.db = db

    def store(self, source_code: str, body: dict[str, Any]) -> InventoryOutcome:
        try:
            conn = self.db.connection()
            try:
                with conn.cursor() as cur:
                    if not db_api.inventory_schema_ready(cur):
                        raise IngestionError(503, "INVENTORY_SCHEMA_NOT_APPLIED", "Apply database migration 025 before using Core inventory.",
                                             retryable=False)
                    source = batches.enabled_source(cur, source_code)
                    try:
                        snap = inventory.validate_snapshot(body, source_code=source["source_code"])
                    except inventory.InventoryRejected as exc:
                        raise IngestionError(422, exc.code, exc.message) from None
                    return _store_snapshot(conn, cur, source["source_id"], snap)
            finally:
                conn.close()
        except DB_ERRORS as exc:
            logger.warning("inventory database unavailable: %s", type(exc).__name__)
            raise IngestionError(503, "SERVICE_UNAVAILABLE", "Database is unavailable; retry the same snapshot.",
                                 retryable=True) from exc
