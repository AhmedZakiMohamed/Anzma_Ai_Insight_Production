"""Customer-managed connector registration, inventory review, sync and status."""
from __future__ import annotations

import hashlib
import json
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

import asyncio

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from app.api.connector_setup_api import _approved_origin
from app.boxes.config.api import SYSTEM_CODES, load_connector_settings
from app.domain.authorization import is_authorized
from connectors.reference_rest.connector import (ConnectorError, ReferenceRESTConnector,
    run_checkpointed_sync)
from connectors.reference_rest.checkpoint import SyncCheckpointStore
from connectors.sdk import ConnectorManifest


CONNECTOR_ID = "anzma.reference-rest"
CONNECTOR_VERSION = ReferenceRESTConnector.manifest.version
MAX_DISCOVERY_EVENTS = 10000
SOURCE_CODE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


class RegisterSourceBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    connector_id: str = Field(min_length=1, max_length=80)
    source_code: str = Field(min_length=1, max_length=64)
    building_code: str = Field(min_length=1, max_length=64)
    system_code: str = Field(min_length=1, max_length=64)
    endpoint_url: str = Field(min_length=8, max_length=512)
    bearer_token: SecretStr


class MappingItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    external_asset_id: str = Field(min_length=1, max_length=128)
    asset_code: str = Field(min_length=1, max_length=64)


class ReviewMappingsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mappings: list[MappingItem] = Field(min_length=1, max_length=500)


class SyncBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    from_utc: str = Field(min_length=20, max_length=40)
    to_utc: str = Field(min_length=20, max_length=40)


def create_router(connect) -> APIRouter:
    router = APIRouter(prefix="/api/v1/connectors", tags=["Connector management"])

    @router.get("/catalog")
    def catalog(request: Request):
        principal = getattr(request.state, "principal", None)
        # Catalog descriptions reveal no tenant data; source operations are scoped separately.
        if principal is not None and not _has_connector_permission_template(principal.grants):
            raise HTTPException(403, detail={"code": "CONNECTOR_ACCESS_DENIED",
                "message": "Your role does not allow connector access."})
        manifest: ConnectorManifest = ReferenceRESTConnector.manifest
        return {"connectors": [{"id": manifest.id, "version": manifest.version,
                "vendor": manifest.vendor, "capabilities": list(manifest.capabilities),
                "supported_domains": list(manifest.supported_domains),
                "qualification": "synthetic_reference_only"}]}

    @router.post("/sources", status_code=201)
    def register_source(body: RegisterSourceBody, request: Request):
        principal = getattr(request.state, "principal", None)
        _authorize(principal, "connectors.manage", body.building_code, body.system_code, "connectors")
        if body.connector_id != CONNECTOR_ID:
            raise HTTPException(422, detail={"code": "CONNECTOR_UNAVAILABLE",
                "message": "This deployment currently packages only the synthetic reference REST connector."})
        if not SOURCE_CODE_RE.fullmatch(body.source_code):
            raise HTTPException(422, detail={"code": "SOURCE_CODE_INVALID", "message": "Enter a valid source code."})
        if body.system_code not in SYSTEM_CODES:
            raise HTTPException(422, detail={"code": "SYSTEM_CODE_INVALID", "message": "Select a supported system code."})
        key, key_id = _encryption_key()
        origin = _approved_origin(body.endpoint_url)
        upstream_token = _validate_secret(body.bearer_token.get_secret_value())
        checked = ReferenceRESTConnector(origin, upstream_token).test_connection()
        if not checked.ok:
            raise HTTPException(422, detail={"code": "CONNECTION_FAILED",
                "message": "The approved endpoint did not pass the read-only history check."})

        ingestion_token = f"azk_{secrets.token_hex(6)}_{secrets.token_urlsafe(32)}"
        key_prefix = ingestion_token.split("_", 2)[1]
        digest = hashlib.sha256(ingestion_token.encode("utf-8")).hexdigest()
        metadata = {"connector_id": body.connector_id, "system_code": body.system_code,
                    "capabilities": list(checked.capabilities), "setup_status": "CONNECTED"}
        try:
            with connect() as conn, conn.cursor() as cur:
                cur.execute("SELECT building_id FROM buildings WHERE building_code=%s", (body.building_code,))
                building = cur.fetchone()
                if building is None:
                    raise HTTPException(422, detail={"code": "BUILDING_NOT_FOUND", "message": "The building code was not found."})
                cur.execute("""INSERT INTO data_sources
                                  (source_code,building_id,source_type,connector_name,connector_version,source_metadata)
                                VALUES (%s,%s,'CONNECTOR',%s,%s,%s::jsonb) RETURNING source_id""",
                            (body.source_code, building["building_id"], body.connector_id, CONNECTOR_VERSION,
                             json.dumps(metadata, separators=(",", ":"))))
                source_id = cur.fetchone()["source_id"]
                cur.execute("""INSERT INTO source_credentials(source_id,key_prefix,key_hash)
                                VALUES (%s,%s,%s)""", (source_id, key_prefix, digest))
                cur.execute("""INSERT INTO connector_source_secrets
                                  (source_id,connector_id,endpoint_origin,upstream_credential_ciphertext,
                                   core_credential_ciphertext,encryption_key_id)
                                VALUES (%s,%s,%s,pgp_sym_encrypt(%s,%s),pgp_sym_encrypt(%s,%s),%s)""",
                            (source_id, body.connector_id, origin, upstream_token, key,
                             ingestion_token, key, key_id))
                cur.execute("""INSERT INTO connector_setup_audit
                                  (actor_user_id,source_id,action_code,details)
                                VALUES (%s,%s,'SOURCE_REGISTERED',%s::jsonb)""",
                            (_user_id(principal), source_id,
                             json.dumps({"connector_id": body.connector_id, "building_code": body.building_code,
                                         "system_code": body.system_code}, separators=(",", ":"))))
        except HTTPException:
            raise
        except Exception as exc:
            if getattr(exc, "pgcode", None) == "23505":
                raise HTTPException(409, detail={"code": "SOURCE_EXISTS", "message": "That source code is already registered."}) from None
            raise
        return {"source_id": source_id, "source_code": body.source_code,
                "building_code": body.building_code, "system_code": body.system_code,
                "connector_id": body.connector_id, "connection_status": "CONNECTED",
                "capabilities": list(checked.capabilities)}

    @router.get("/sources")
    def list_sources(request: Request, building_code: str | None = Query(default=None),
                     system_code: str | None = Query(default=None)):
        principal = getattr(request.state, "principal", None)
        if principal is not None:
            if not building_code or not system_code:
                raise HTTPException(422, detail={"code": "CONNECTOR_SCOPE_REQUIRED",
                    "message": "Select one building and system to list its connectors."})
            _authorize(principal, "connectors.read", building_code, system_code, "connectors")
        with connect() as conn, conn.cursor() as cur:
            cur.execute("""SELECT ds.source_id,ds.source_code,b.building_code,ds.connector_name,
                                  ds.connector_version,ds.status,ds.last_received_at,ds.last_success_at,
                                  ds.last_error_at,ds.last_error,ds.source_metadata
                             FROM data_sources ds JOIN buildings b USING(building_id)
                            WHERE ds.source_type='CONNECTOR' AND (%s::text IS NULL OR b.building_code=%s)
                              AND (%s::text IS NULL OR ds.source_metadata->>'system_code'=%s)
                            ORDER BY b.building_code,ds.source_code""",
                        (building_code, building_code, system_code, system_code))
            rows = cur.fetchall()
        return {"sources": [{"source_id": r["source_id"], "source_code": r["source_code"],
                "building_code": r["building_code"], "connector_id": r["connector_name"],
                "connector_version": r["connector_version"], "status": r["status"],
                "last_received_at": _iso(r["last_received_at"]), "last_success_at": _iso(r["last_success_at"]),
                "last_error_at": _iso(r["last_error_at"]), "last_error": r["last_error"],
                "metadata": r["source_metadata"]} for r in rows]}

    @router.post("/sources/{source_code}/discover")
    def discover_source(source_code: str, from_utc: str, to_utc: str, request: Request):
        principal = getattr(request.state, "principal", None)
        context = _source_context(connect, source_code)
        _authorize(principal, "connectors.read", context["building_code"], context["system_code"], "connectors")
        start, end = _utc_window(from_utc, to_utc)
        key, key_id = _encryption_key()
        with connect() as conn, conn.cursor() as cur:
            cur.execute("""SELECT endpoint_origin,pgp_sym_decrypt(upstream_credential_ciphertext,%s) AS credential
                             FROM connector_source_secrets WHERE source_id=%s AND encryption_key_id=%s""",
                        (key, context["source_id"], key_id))
            secrets_row = cur.fetchone()
        if not secrets_row:
            raise HTTPException(409, detail={"code": "CONNECTOR_SECRET_MISSING", "message": "Re-enter the connector credentials."})
        try:
            assets: dict[str, list] = {}
            cursor = None
            event_count = 0
            source_complete = True
            for _ in range(100):
                page = ReferenceRESTConnector(secrets_row["endpoint_origin"], secrets_row["credential"]).read_events(
                    start, end, cursor=cursor, limit=100)
                source_complete = source_complete and page.complete
                for event in page.items:
                    found = assets.setdefault(event.asset_external_id, [])
                    found.append(event.observed_at)
                    event_count += 1
                    if event_count > MAX_DISCOVERY_EVENTS:
                        raise HTTPException(413, detail={"code": "DISCOVERY_LIMIT", "message": "The selected discovery window is too large."})
                cursor = page.next_cursor
                if cursor is None:
                    break
            else:
                raise HTTPException(502, detail={"code": "DISCOVERY_PAGE_LIMIT", "message": "The source exceeded the page limit."})
        except ConnectorError:
            raise HTTPException(502, detail={"code": "DISCOVERY_FAILED", "message": "The source inventory could not be read."}) from None
        now = datetime.now(timezone.utc)
        with connect() as conn, conn.cursor() as cur:
            for external_id, stamps in assets.items():
                first = min(datetime.fromisoformat(s.replace("Z", "+00:00")) for s in stamps)
                last = max(datetime.fromisoformat(s.replace("Z", "+00:00")) for s in stamps)
                cur.execute("""INSERT INTO connector_discovered_assets
                                  (source_id,external_asset_id,first_seen_at,last_seen_at,observation_count,discovered_at)
                                VALUES (%s,%s,%s,%s,%s,%s)
                                ON CONFLICT (source_id,external_asset_id) DO UPDATE SET
                                  first_seen_at=LEAST(connector_discovered_assets.first_seen_at,EXCLUDED.first_seen_at),
                                  last_seen_at=GREATEST(connector_discovered_assets.last_seen_at,EXCLUDED.last_seen_at),
                                  observation_count=connector_discovered_assets.observation_count+EXCLUDED.observation_count,
                                  discovered_at=EXCLUDED.discovered_at""",
                            (context["source_id"], external_id, first, last, len(stamps), now))
            cur.execute("""SELECT d.external_asset_id,d.first_seen_at,d.last_seen_at,d.observation_count,
                                  d.approved_asset_id,a.asset_code,a.name AS asset_name
                             FROM connector_discovered_assets d
                             LEFT JOIN assets a ON a.asset_id=d.approved_asset_id
                            WHERE d.source_id=%s ORDER BY d.external_asset_id""", (context["source_id"],))
            rows = cur.fetchall()
        return {"source_code": source_code, "inventory_kind": "assets_observed_in_selected_event_history",
                "history_window": {"from_utc": start, "to_utc": end},
                "history_complete": source_complete,
                "limitation": "Inventory is inferred from event history, not full equipment discovery; assets with no event in this window may be absent.",
                "items": [{"external_asset_id": row["external_asset_id"],
                    "first_seen_at": _iso(row["first_seen_at"]), "last_seen_at": _iso(row["last_seen_at"]),
                    "observations_in_this_window": len(assets.get(row["external_asset_id"], [])),
                    "mapping_status": "APPROVED" if row["approved_asset_id"] else "NEEDS_REVIEW",
                    "asset": ({"asset_code": row["asset_code"], "name": row["asset_name"]}
                              if row["approved_asset_id"] else None)} for row in rows]}

    @router.get("/sources/{source_code}/mapping-options")
    def mapping_options(source_code: str, request: Request):
        principal = getattr(request.state, "principal", None)
        context = _source_context(connect, source_code)
        _authorize(principal, "mappings.review", context["building_code"], context["system_code"], "connectors")
        with connect() as conn, conn.cursor() as cur:
            cur.execute("""SELECT a.asset_code,a.name,a.asset_type,l.name AS location_name
                             FROM assets a JOIN system_types st USING(system_type_id)
                             JOIN locations l USING(location_id) JOIN buildings b USING(building_id)
                            WHERE b.building_code=%s AND st.code=%s AND a.lifecycle_status='ACTIVE'
                            ORDER BY a.asset_code""", (context["building_code"], context["system_code"]))
            rows = cur.fetchall()
        return {"building_code": context["building_code"], "system_code": context["system_code"],
                "items": [{"asset_code": r["asset_code"], "name": r["name"],
                    "asset_type": r["asset_type"], "location": r["location_name"]} for r in rows]}

    @router.put("/sources/{source_code}/mappings")
    def approve_mappings(source_code: str, body: ReviewMappingsBody, request: Request):
        principal = getattr(request.state, "principal", None)
        context = _source_context(connect, source_code)
        _authorize(principal, "mappings.review", context["building_code"], context["system_code"], "connectors")
        external_ids = [item.external_asset_id for item in body.mappings]
        if len(set(external_ids)) != len(external_ids):
            raise HTTPException(422, detail={"code": "DUPLICATE_MAPPING", "message": "Each discovered asset may appear once per review."})
        approved = []
        with connect() as conn, conn.cursor() as cur:
            for item in body.mappings:
                cur.execute("""SELECT a.asset_id,a.asset_code FROM assets a
                                 JOIN system_types st USING(system_type_id)
                                 JOIN locations l USING(location_id) JOIN buildings b USING(building_id)
                                WHERE b.building_code=%s AND st.code=%s AND a.asset_code=%s
                                  AND a.lifecycle_status='ACTIVE'""",
                            (context["building_code"], context["system_code"], item.asset_code))
                asset = cur.fetchone()
                if asset is None:
                    raise HTTPException(422, detail={"code": "ASSET_OUT_OF_SCOPE",
                        "message": "A selected asset is not active in the source building and system."})
                cur.execute("SELECT 1 FROM connector_discovered_assets WHERE source_id=%s AND external_asset_id=%s",
                            (context["source_id"], item.external_asset_id))
                if cur.fetchone() is None:
                    raise HTTPException(422, detail={"code": "ASSET_NOT_DISCOVERED",
                        "message": "A source asset must be discovered before mapping approval."})
                cur.execute("""SELECT asset_id FROM asset_external_ids
                                WHERE source_id=%s AND external_id=%s""",
                            (context["source_id"], item.external_asset_id))
                existing = cur.fetchone()
                if existing and existing["asset_id"] != asset["asset_id"]:
                    raise HTTPException(409, detail={"code": "MAPPING_CONFLICT",
                        "message": "This source asset is already mapped to a different Anzma asset."})
                if not existing:
                    cur.execute("INSERT INTO asset_external_ids(source_id,external_id,asset_id) VALUES (%s,%s,%s)",
                                (context["source_id"], item.external_asset_id, asset["asset_id"]))
                cur.execute("""UPDATE connector_discovered_assets SET approved_asset_id=%s,
                                   mapping_approved_at=now(),mapping_approved_by=%s
                                WHERE source_id=%s AND external_asset_id=%s""",
                            (asset["asset_id"], _user_id(principal), context["source_id"], item.external_asset_id))
                approved.append({"external_asset_id": item.external_asset_id, "asset_code": asset["asset_code"]})
            cur.execute("""INSERT INTO connector_setup_audit
                              (actor_user_id,source_id,action_code,details)
                            VALUES (%s,%s,'MAPPINGS_APPROVED',%s::jsonb)""",
                        (_user_id(principal), context["source_id"],
                         json.dumps({"mapping_count": len(approved)}, separators=(",", ":"))))
        return {"source_code": source_code, "approved_count": len(approved), "mappings": approved}

    @router.post("/sources/{source_code}/sync", status_code=202)
    def start_sync(source_code: str, body: SyncBody, request: Request):
        principal = getattr(request.state, "principal", None)
        context = _source_context(connect, source_code)
        _authorize(principal, "sync.manage", context["building_code"], context["system_code"], "connectors")
        start, end = _utc_window(body.from_utc, body.to_utc)
        key, _ = _encryption_key()
        with connect() as conn, conn.cursor() as cur:
            cur.execute("""SELECT requested_from,requested_to,status FROM connector_sync_runs
                            WHERE source_id=%s ORDER BY created_at DESC,run_id DESC LIMIT 1""",
                        (context["source_id"],))
            previous = cur.fetchone()
            if previous and previous["status"] in {"FAILED", "INCOMPLETE"}:
                if (_iso(previous["requested_from"]) != start or _iso(previous["requested_to"]) != end):
                    raise HTTPException(409, detail={"code": "INCOMPLETE_RANGE_MUST_RESUME",
                        "message": "Resume the previously incomplete time range before selecting a new range."})
            cur.execute("""SELECT count(*) AS pending FROM connector_discovered_assets
                            WHERE source_id=%s AND approved_asset_id IS NULL""", (context["source_id"],))
            pending = cur.fetchone()["pending"]
            if pending:
                raise HTTPException(409, detail={"code": "MAPPINGS_PENDING",
                    "message": "Review and approve all discovered source assets before synchronization."})
            cur.execute("""INSERT INTO connector_sync_runs
                              (source_id,requested_from,requested_to,status,requested_by)
                            VALUES (%s,%s,%s,'QUEUED',%s) RETURNING run_id""",
                        (context["source_id"], start, end, _user_id(principal)))
            run_id = cur.fetchone()["run_id"]
        return {"run_id": str(run_id), "source_code": source_code, "status": "QUEUED"}

    @router.get("/sources/{source_code}/sync-status")
    def sync_status(source_code: str, request: Request, limit: int = Query(20, ge=1, le=100)):
        principal = getattr(request.state, "principal", None)
        context = _source_context(connect, source_code)
        _authorize(principal, "source_health.read", context["building_code"], context["system_code"], "connectors")
        with connect() as conn, conn.cursor() as cur:
            cur.execute("""SELECT run_id,requested_from,requested_to,status,source_complete,page_count,
                                  accepted_count,duplicate_count,rejected_count,error_code,error_message,
                                  created_at,started_at,finished_at
                             FROM connector_sync_runs WHERE source_id=%s
                            ORDER BY created_at DESC,run_id DESC LIMIT %s""",
                        (context["source_id"], limit))
            rows = cur.fetchall()
        return {"source_code": source_code, "runs": [{"run_id": str(r["run_id"]),
                "from_utc": _iso(r["requested_from"]), "to_utc": _iso(r["requested_to"]),
                "status": r["status"], "source_complete": r["source_complete"], "page_count": r["page_count"],
                "accepted_count": r["accepted_count"], "duplicate_count": r["duplicate_count"],
                "rejected_count": r["rejected_count"], "error_code": r["error_code"],
                "error_message": r["error_message"], "created_at": _iso(r["created_at"]),
                "started_at": _iso(r["started_at"]), "finished_at": _iso(r["finished_at"])} for r in rows]}

    return router


def _run_sync(connect, run_id: str, source_code: str, building_code: str, start: str, end: str) -> None:
    try:
        key, key_id = _encryption_key()
        with connect() as conn, conn.cursor() as cur:
            cur.execute("""SELECT ds.source_id,ss.endpoint_origin,
                                  pgp_sym_decrypt(ss.upstream_credential_ciphertext,%s) AS upstream_token,
                                  pgp_sym_decrypt(ss.core_credential_ciphertext,%s) AS core_token
                             FROM data_sources ds JOIN connector_source_secrets ss USING(source_id)
                            WHERE ds.source_code=%s AND ss.encryption_key_id=%s""", (key, key, source_code, key_id))
            row = cur.fetchone()
            if row is None:
                raise ConnectorError("Connector configuration is unavailable.")
            source_id = row["source_id"]
            cur.execute("UPDATE connector_sync_runs SET status='RUNNING',started_at=now() WHERE run_id=%s", (run_id,))
            endpoint_origin, upstream_token, core_token = row["endpoint_origin"], row["upstream_token"], row["core_token"]
        connector = ReferenceRESTConnector(endpoint_origin, upstream_token)
        connector_settings = load_connector_settings()
        checkpoint_dir = Path(connector_settings.state_dir)
        checkpoint_dir.mkdir(parents=True, exist_ok=True)
        checkpoint = SyncCheckpointStore(str(checkpoint_dir / f"source-{source_id}.sqlite3"))
        result = run_checkpointed_sync(connector, checkpoint, source_code, building_code, start, end,
            connector_settings.core_url, core_token)
        core_results = result.get("core_results", [])
        counts = {key: sum(int((item.get("counts") or {}).get(key, 0)) for item in core_results)
                  for key in ("accepted", "duplicate", "rejected")}
        status = "COMPLETE" if result.get("status") == "COMPLETE" and result.get("complete") else "INCOMPLETE"
        with connect() as conn, conn.cursor() as cur:
            cur.execute("""UPDATE connector_sync_runs SET status=%s,source_complete=%s,page_count=%s,
                               accepted_count=%s,duplicate_count=%s,rejected_count=%s,finished_at=now()
                            WHERE run_id=%s""",
                        (status, bool(result.get("complete")), int(result.get("page_count", 0)),
                         counts["accepted"], counts["duplicate"], counts["rejected"], run_id))
            cur.execute("UPDATE data_sources SET status=%s,last_error=NULL WHERE source_id=%s",
                        ("ACTIVE" if status == "COMPLETE" else "DEGRADED", source_id))
    except Exception:
        with connect() as conn, conn.cursor() as cur:
            cur.execute("""UPDATE connector_sync_runs SET status='FAILED',error_code='SYNC_FAILED',
                               error_message='The source synchronization failed. Review connector health and retry.',
                               finished_at=now() WHERE run_id=%s""", (run_id,))
            cur.execute("UPDATE data_sources SET status='DEGRADED',last_error_at=now(),last_error=%s WHERE source_code=%s",
                        ("SYNC_FAILED: synchronization failed", source_code))


async def sync_worker(connect) -> None:
    """Poll durable sync jobs and resume an interrupted checkpoint after restart."""
    lock_conn = None
    try:
        while True:
            try:
                if lock_conn is None:
                    lock_conn = await asyncio.to_thread(_acquire_worker_lock, connect)
                    if lock_conn is None:
                        await asyncio.sleep(10)
                        continue
                with connect() as conn, conn.cursor() as cur:
                    cur.execute("""SELECT r.run_id::text,r.requested_from,r.requested_to,ds.source_code,b.building_code
                                     FROM connector_sync_runs r JOIN data_sources ds USING(source_id)
                                     JOIN buildings b USING(building_id)
                                    WHERE r.status IN ('QUEUED','RUNNING')
                                    ORDER BY r.created_at,r.run_id LIMIT 1""")
                    job = cur.fetchone()
                if job is None:
                    await asyncio.sleep(3)
                    continue
                await asyncio.to_thread(_run_sync, connect, job["run_id"], job["source_code"],
                    job["building_code"], _iso(job["requested_from"]), _iso(job["requested_to"]))
            except asyncio.CancelledError:
                raise
            except Exception:
                await asyncio.sleep(15)
    finally:
        if lock_conn is not None:
            try:
                with lock_conn.cursor() as cur:
                    cur.execute("SELECT pg_advisory_unlock(%s)", (915300413,))
                lock_conn.commit()
                lock_conn.close()
            except Exception:
                pass


def _acquire_worker_lock(connect):
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT pg_try_advisory_lock(%s) AS acquired", (915300413,))
            acquired = cur.fetchone()["acquired"]
        conn.commit()
        if acquired:
            return conn
        conn.close()
        return None
    except Exception:
        conn.close()
        raise


def _source_context(connect, source_code: str) -> dict:
    with connect() as conn, conn.cursor() as cur:
        cur.execute("""SELECT ds.source_id,ds.source_code,ds.source_metadata,b.building_code
                         FROM data_sources ds JOIN buildings b USING(building_id)
                        WHERE ds.source_code=%s AND ds.source_type='CONNECTOR' AND ds.status<>'DISABLED'""",
                    (source_code,))
        row = cur.fetchone()
    if row is None:
        raise HTTPException(404, detail={"code": "SOURCE_NOT_FOUND", "message": "The connector source was not found."})
    metadata = row["source_metadata"] or {}
    return {"source_id": row["source_id"], "source_code": row["source_code"],
            "building_code": row["building_code"], "system_code": metadata.get("system_code", "")}


def _authorize(principal, permission: str, building: str, system: str, category: str) -> None:
    if principal is not None and not is_authorized(principal.grants, permission,
            building_code=building, system_code=system, data_category=category):
        raise HTTPException(403, detail={"code": "CONNECTOR_SCOPE_DENIED",
            "message": "Your role does not allow this action for the selected building, system, and data category."})


def _has_connector_permission_template(grants) -> bool:
    from app.domain.authorization import ROLE_DEFINITIONS
    return any((ROLE_DEFINITIONS.get(g.role_code) is not None and
                bool({"connectors.read", "connectors.manage", "mappings.review", "sync.manage"}
                     & ROLE_DEFINITIONS[g.role_code].permissions)) for g in grants)


def _user_id(principal):
    if principal is None:
        return None
    try:
        return UUID(str(principal.user_id))
    except (ValueError, TypeError):
        return None


def _encryption_key() -> tuple[str, str]:
    connector_settings = load_connector_settings()
    key, key_id = connector_settings.encryption_key, connector_settings.encryption_key_id
    if len(key) < 32 or len(key_id) > 80:
        raise HTTPException(503, detail={"code": "CONNECTOR_VAULT_UNAVAILABLE",
            "message": "The deployment has not configured connector credential protection."})
    return key, key_id


def _validate_secret(value: str) -> str:
    if not value or len(value) > 4096 or any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise HTTPException(422, detail={"code": "CREDENTIAL_INVALID", "message": "The credential is invalid."})
    return value


def _utc_window(start: str, end: str) -> tuple[str, str]:
    parsed = []
    for value in (start, end):
        try:
            stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except (ValueError, AttributeError):
            raise HTTPException(422, detail={"code": "TIME_RANGE_INVALID", "message": "Use ISO-8601 UTC timestamps."}) from None
        if stamp.tzinfo is None or stamp.utcoffset() != timezone.utc.utcoffset(stamp):
            raise HTTPException(422, detail={"code": "TIME_RANGE_INVALID", "message": "Time range timestamps must be UTC."})
        parsed.append(stamp.astimezone(timezone.utc))
    if parsed[1] <= parsed[0]:
        raise HTTPException(422, detail={"code": "TIME_RANGE_INVALID", "message": "The end time must be after the start time."})
    return tuple(stamp.isoformat(timespec="seconds").replace("+00:00", "Z") for stamp in parsed)


def _iso(value):
    return value.isoformat().replace("+00:00", "Z") if value else None
