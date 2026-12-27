"""Vendor-neutral validation and persistence for canonical Core ingestion batches (Ingestion box, private)."""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID, uuid4

from app.boxes.db.api import json_param
from app.boxes.ingestion.errors import IdentityNotFound, IngestionError, RecordRejected
from app.boxes.ingestion.impl.identity_pg import IdentityPostgresStore
from app.boxes.ingestion.types import IdentityMappings, parse_key_prefix


CONTRACT_VERSION = "1.0"   # the ingest 1.0 WIRE version (not the box CONTRACT_VERSION in api.py)
MAX_RECORDS = 5000
MAX_OPAQUE_BYTES = 8192
FUTURE_TOLERANCE = timedelta(minutes=5)
ASSET_CODE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
REASON_CODE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
QUALITY = {"GOOD", "UNCERTAIN", "BAD"}
REPLAY_CONNECTOR = "anzma.core-replay"   # alerts skips it when it reads a source's latest connector status
SCOPES = {"telemetry": "ingest:telemetry", "event": "ingest:event", "state": "ingest:state"}


def json_hash(value: dict[str, Any]) -> str:
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def authenticate(cur, authorization: str | None) -> dict[str, Any]:
    if authorization is None or not authorization.strip():
        raise IngestionError(401, "AUTH_MISSING", "A source API key is required.")
    if not authorization.startswith("Bearer "):
        raise IngestionError(401, "AUTH_INVALID", "A valid source API key is required.")
    token = authorization[7:].strip()
    prefix = parse_key_prefix(token)
    if not prefix:
        raise IngestionError(401, "AUTH_INVALID", "A valid source API key is required.")
    cur.execute(
        """SELECT c.credential_id, c.source_id, c.key_hash, c.scopes, c.revoked_at, c.expires_at,
                  s.source_code, s.building_id, s.status, s.max_backdate_days
           FROM source_credentials c JOIN data_sources s USING (source_id)
           WHERE c.key_prefix = %s""", (prefix,)
    )
    row = cur.fetchone()
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    if not row or not hmac.compare_digest(row["key_hash"].strip(), digest):
        raise IngestionError(401, "AUTH_INVALID", "A valid source API key is required.")
    now = datetime.now(timezone.utc)
    if row["revoked_at"] is not None or (row["expires_at"] is not None and row["expires_at"] <= now) \
            or row["status"] in {"DISABLED", "ERROR"}:
        raise IngestionError(403, "SOURCE_DISABLED", "This source credential is disabled.")
    cur.execute("UPDATE source_credentials SET last_used_at = %s WHERE credential_id = %s", (now, row["credential_id"]))
    return dict(row)


def enabled_source(cur, source_code: str) -> dict[str, Any]:
    """Trusted in-process path (no key): the source must exist and not be DISABLED or ERROR."""
    cur.execute("SELECT source_id, source_code, status FROM data_sources WHERE source_code = %s", (source_code,))
    row = cur.fetchone()
    if not row:
        raise IngestionError(404, "SOURCE_NOT_FOUND", "Source was not found.")
    if row["status"] in {"DISABLED", "ERROR"}:
        raise IngestionError(403, "SOURCE_DISABLED", "This source is disabled.")
    return dict(row)


def parse_timestamp(value: Any, label: str, received_at: datetime) -> datetime:
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?Z", value):
        raise RecordRejected("INVALID_TIMESTAMP", f"{label} must be RFC 3339 UTC with a trailing Z.")
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as exc:
        raise RecordRejected("INVALID_TIMESTAMP", f"{label} is not a valid timestamp.") from exc
    if parsed > received_at + FUTURE_TOLERANCE:
        raise RecordRejected("FUTURE_TIMESTAMP", f"{label} is more than five minutes in the future.")
    return parsed.astimezone(timezone.utc)


def _observed_at(record: dict[str, Any], source: dict[str, Any], received_at: datetime) -> datetime:
    observed_at = parse_timestamp(record.get("observed_at"), "observed_at", received_at)
    max_backdate_days = source.get("max_backdate_days")
    max_backdate_days = 90 if max_backdate_days is None else max_backdate_days
    if observed_at < received_at - timedelta(days=max_backdate_days):
        raise RecordRejected("TIMESTAMP_TOO_OLD", f"observed_at exceeds the {max_backdate_days}-day back-date limit.")
    return observed_at


def _opaque(value: Any, label: str, *, required_type=dict) -> Any:
    if value is None:
        return None
    if not isinstance(value, required_type):
        raise RecordRejected("SCHEMA_INVALID", f"{label} must be an object.")
    if len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > MAX_OPAQUE_BYTES:
        raise RecordRejected("PAYLOAD_TOO_LARGE", f"{label} exceeds 8 KiB.")
    return value


def _resolve_asset(cur, source: dict[str, Any], building_code: str, asset: Any) -> dict[str, Any]:
    if not isinstance(asset, dict) or set(asset) not in ({"asset_code"}, {"external_id"}):
        raise RecordRejected("SCHEMA_INVALID", "asset must contain exactly one of asset_code or external_id.")
    if asset.get("asset_code") is not None:
        code = asset["asset_code"]
        if not isinstance(code, str) or not ASSET_CODE.fullmatch(code):
            raise RecordRejected("SCHEMA_INVALID", "asset_code has an invalid format.")
        cur.execute(
            """SELECT a.asset_id, a.system_type_id FROM assets a JOIN locations l USING (location_id)
               JOIN buildings b USING (building_id)
               WHERE a.asset_code=%s AND b.building_code=%s AND b.building_id=%s""",
            (code, building_code, source["building_id"]),
        )
        row = cur.fetchone()
        if not row:
            cur.execute("""SELECT l.building_id FROM assets a JOIN locations l USING(location_id)
                           WHERE a.asset_code=%s""", (code,))
            other_building = cur.fetchone()
            if other_building:
                raise RecordRejected("ASSET_NOT_PERMITTED", "Asset is outside this source's building scope.")
            raise RecordRejected("ASSET_UNRESOLVED", "Asset is not registered or mapped within this source's building.")
        return {**dict(row), "external_id": None}

    external_id = asset["external_id"]
    if not isinstance(external_id, str) or not 1 <= len(external_id) <= 128:
        raise RecordRejected("SCHEMA_INVALID", "external_id must contain 1 to 128 characters.")
    try:
        mapping = IdentityMappings(IdentityPostgresStore(cur)).resolve_asset(
            source_code=source["source_code"], external_id=external_id)
    except IdentityNotFound:
        mapping = None
    # Lookup is scoped to (source_id, external_id). An ID mapped only under another source is simply unresolved;
    # never probe other sources (that leaked identity across sources/buildings).
    if mapping is None or mapping.building_id != source["building_id"]:
        raise RecordRejected("ASSET_UNRESOLVED", "Asset is not registered or mapped within this source's building.")
    return {"asset_id": mapping.asset_id, "system_type_id": mapping.system_type_id, "external_id": external_id}


def _validate_record(cur, source: dict[str, Any], building_code: str, record: Any,
                     received_at: datetime) -> tuple[str, dict[str, Any], list[dict[str, Any]]]:
    if not isinstance(record, dict):
        raise RecordRejected("SCHEMA_INVALID", "Record must be a JSON object.")
    kind = record.get("record_type")
    if kind not in SCOPES:
        raise RecordRejected("UNKNOWN_RECORD_TYPE", "record_type must be telemetry, event, or state.")
    warnings = [{"code": "UNKNOWN_FIELD", "message": f"unknown field '{key}' ignored"}
                for key in sorted(set(record) - _allowed_fields(kind))]
    if SCOPES[kind] not in (source.get("scopes") or []):
        raise RecordRejected("SCOPE_DENIED", f"This API key cannot ingest {kind} records.")
    asset = _resolve_asset(cur, source, building_code, record.get("asset"))
    metadata = _opaque(record.get("source_metadata"), "source_metadata")

    if kind == "telemetry":
        required = ("metric_code", "value", "unit")
        if any(k not in record for k in required):
            raise RecordRejected("SCHEMA_INVALID", "telemetry requires metric_code, value, and unit.")
        metric_code, value, unit = record["metric_code"], record["value"], record["unit"]
        if not isinstance(metric_code, str) or not isinstance(unit, str):
            raise RecordRejected("SCHEMA_INVALID", "metric_code and unit must be strings.")
        quality = record.get("quality", "GOOD")
        if not isinstance(quality, str) or quality not in QUALITY:
            raise RecordRejected("SCHEMA_INVALID", "quality must be GOOD, UNCERTAIN, or BAD.")
        cur.execute(
            """SELECT m.metric_id, m.unit, m.min_plausible, m.max_plausible,
                      (c.metric_id IS NOT NULL) AS compatible
               FROM metric_types m LEFT JOIN metric_type_system_compat c
                 ON c.metric_id=m.metric_id AND c.system_type_id=%s
               WHERE m.name=%s""", (asset["system_type_id"], metric_code)
        )
        metric = cur.fetchone()
        if not metric:
            raise RecordRejected("UNKNOWN_METRIC", "Metric is not registered.")
        if not metric["compatible"]:
            raise RecordRejected("METRIC_NOT_COMPATIBLE", "Metric is not compatible with the asset system.")
        if metric["unit"] != unit:
            raise RecordRejected("UNIT_MISMATCH", f"unit '{unit}' does not match canonical unit '{metric['unit']}'.")
        observed_at = _observed_at(record, source, received_at)
        if isinstance(value, bool) or not isinstance(value, (int, float)) \
                or not -sys.float_info.max <= value <= sys.float_info.max:   # NaN, infinity, an int no float holds
            raise RecordRejected("INVALID_VALUE", "value must be a finite JSON number.")
        if metric["min_plausible"] is not None and float(value) < float(metric["min_plausible"]):
            quality = "BAD"
            warnings.append({"code": "OUT_OF_PLAUSIBLE_RANGE", "message": "value is below metric min_plausible; stored as BAD"})
        if metric["max_plausible"] is not None and float(value) > float(metric["max_plausible"]):
            quality = "BAD"
            warnings.append({"code": "OUT_OF_PLAUSIBLE_RANGE", "message": "value is above metric max_plausible; stored as BAD"})
        return kind, {"asset_id": asset["asset_id"], "metric_id": metric["metric_id"], "value": float(value),
                      "quality": quality, "observed_at": observed_at, "source_metadata": metadata}, warnings

    if kind == "event":
        event_type = record.get("event_type")
        event_id = record.get("source_event_id")
        if not isinstance(event_id, str) or not 1 <= len(event_id) <= 128:
            raise RecordRejected("SCHEMA_INVALID", "event source_event_id must contain 1 to 128 characters.")
        if not isinstance(event_type, str):
            raise RecordRejected("SCHEMA_INVALID", "event_type must be a string.")
        severity = record.get("severity", "INFO")
        if not isinstance(severity, str) or severity.lower() not in {"info", "warning", "critical"}:
            raise RecordRejected("SCHEMA_INVALID", "severity must be INFO, WARNING, or CRITICAL.")
        details = _opaque(record.get("details"), "details") or {}
        cur.execute(
            """SELECT t.event_type_id, (c.event_type_id IS NOT NULL) AS compatible
               FROM event_types t LEFT JOIN event_type_system_compat c
                 ON c.event_type_id=t.event_type_id AND c.system_type_id=%s
               WHERE t.name=%s""", (asset["system_type_id"], event_type.lower())
        )
        event = cur.fetchone()
        if not event:
            raise RecordRejected("UNKNOWN_EVENT_TYPE", "Event type is not registered.")
        if not event["compatible"]:
            raise RecordRejected("EVENT_NOT_COMPATIBLE", "Event type is not compatible with the asset system.")
        observed_at = _observed_at(record, source, received_at)
        return kind, {"asset_id": asset["asset_id"], "event_type_id": event["event_type_id"],
                      "source_event_id": event_id, "severity": severity.lower(), "details": details,
                      "observed_at": observed_at, "source_metadata": metadata,
                      "external_id": asset["external_id"]}, warnings

    state_value = record.get("reported_state")
    availability = record.get("availability")
    state_values = {"RUNNING", "STOPPED", "STANDBY", "FAULT", "UNKNOWN"}
    availability_values = {"AVAILABLE", "UNAVAILABLE", "UNKNOWN"}
    if state_value is not None and (not isinstance(state_value, str) or state_value not in state_values):
        raise RecordRejected("SCHEMA_INVALID", "reported_state is not a supported state.")
    if availability is not None and (not isinstance(availability, str) or availability not in availability_values):
        raise RecordRejected("SCHEMA_INVALID", "availability is not a supported value.")
    if state_value is None and availability is None:
        raise RecordRejected("SCHEMA_INVALID", "state requires reported_state or availability.")
    reason_code = record.get("reason_code")
    message = record.get("message")
    if reason_code is not None and (not isinstance(reason_code, str) or not REASON_CODE.fullmatch(reason_code)):
        raise RecordRejected("SCHEMA_INVALID", "reason_code must use UPPER_SNAKE format.")
    if message is not None and (not isinstance(message, str) or len(message) > 500):
        raise RecordRejected("SCHEMA_INVALID", "message must be a string of at most 500 characters.")
    observed_at = _observed_at(record, source, received_at)
    return kind, {"asset_id": asset["asset_id"], "reported_state": state_value, "availability": availability,
                  "reason_code": reason_code, "message": message, "observed_at": observed_at,
                  "source_metadata": metadata, "external_id": asset["external_id"]}, warnings


def _allowed_fields(kind: str) -> set[str]:
    common = {"record_type", "asset", "observed_at", "source_metadata"}
    return common | {
        "telemetry": {"metric_code", "value", "unit", "quality"},
        "event": {"source_event_id", "event_type", "severity", "details"},
        "state": {"reported_state", "availability", "reason_code", "message"},
    }[kind]


def _same_measurement(existing: dict[str, Any], record: dict[str, Any]) -> bool:
    prior = float(existing["value"])
    incoming = record["value"]
    prior_quality = existing["quality"] or "GOOD"  # legacy rows predate the quality column
    return abs(prior - incoming) <= 1e-9 * max(1.0, abs(prior)) and prior_quality == record["quality"]


def _insert_record(cur, source: dict[str, Any], batch_pk: int, contract_version: str,
                   kind: str, value: dict[str, Any], received_at: datetime) -> tuple[str, int | None]:
    if kind == "telemetry":
        cur.execute(
            """INSERT INTO telemetry_records
                  (asset_id, metric_id, ts, value, source_id, received_at, quality,
                  ingestion_batch_id, contract_version, source_metadata)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT DO NOTHING RETURNING telemetry_id""",
            (value["asset_id"], value["metric_id"], value["observed_at"], value["value"], source["source_id"],
             received_at, value["quality"], batch_pk, contract_version,
             json_param(cur, value["source_metadata"]) if value["source_metadata"] is not None else None),
        )
        row = cur.fetchone()
        if row:
            return "accepted", row["telemetry_id"]
        cur.execute("SELECT value, quality FROM telemetry_records WHERE asset_id=%s AND metric_id=%s AND ts=%s",
                    (value["asset_id"], value["metric_id"], value["observed_at"]))
        existing = cur.fetchone()
        if existing and _same_measurement(existing, value):
            return "duplicate", None
        raise RecordRejected("CONFLICT", "A different value is already stored for this asset, metric, and observed_at; first write was preserved.")

    if kind == "event":
        cur.execute(
            """INSERT INTO event_records
                   (asset_id,event_type_id,ts,severity,details,source_id,received_at,source_event_id,
                    ingestion_batch_id,contract_version,source_metadata,external_id)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
               ON CONFLICT DO NOTHING RETURNING event_id""",
            (value["asset_id"], value["event_type_id"], value["observed_at"], value["severity"],
             json_param(cur, value["details"]), source["source_id"], received_at, value["source_event_id"],
             batch_pk, contract_version,
             json_param(cur, value["source_metadata"])
             if value["source_metadata"] is not None else None,
             value["external_id"]),
        )
        row = cur.fetchone()
        if row:
            return "accepted", row["event_id"]
        cur.execute(
            """SELECT event_type_id, severity, details, ts FROM event_records
               WHERE source_id=%s AND source_event_id=%s""", (source["source_id"], value["source_event_id"])
        )
        existing = cur.fetchone()
        if existing and existing["event_type_id"] == value["event_type_id"] \
                and existing["severity"] == value["severity"] and (existing["details"] or {}) == value["details"] \
                and existing["ts"] == value["observed_at"]:
            return "duplicate", None
        raise RecordRejected("CONFLICT", "An event already occupies this source identity or legacy event key; it was preserved.")

    cur.execute(
        """INSERT INTO equipment_state_records
               (source_id,asset_id,observed_at,received_at,reported_state,availability,reason_code,message,
                source_metadata,contract_version,ingestion_batch_id,external_id)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
           ON CONFLICT DO NOTHING RETURNING state_id""",
        (source["source_id"], value["asset_id"], value["observed_at"], received_at, value["reported_state"],
         value["availability"], value["reason_code"], value["message"],
         json_param(cur, value["source_metadata"]) if value["source_metadata"] is not None else None,
         contract_version, batch_pk, value["external_id"])
    )
    row = cur.fetchone()
    if row:
        return "accepted", row["state_id"]
    cur.execute(
        """SELECT reported_state, availability, reason_code, message FROM equipment_state_records
           WHERE source_id=%s AND asset_id=%s AND observed_at=%s""",
        (source["source_id"], value["asset_id"], value["observed_at"]),
    )
    existing = cur.fetchone()
    if existing and all(existing[k] == value[k] for k in ("reported_state", "availability", "reason_code", "message")):
        return "duplicate", None
    raise RecordRejected("CONFLICT", "A different state update exists for this source, asset, and observed_at; first write was preserved.")


def process_batch(cur, source: dict[str, Any], body: dict[str, Any], received_at: datetime) -> tuple[dict[str, Any], bool]:
    batch_text = str(body["batch_id"])
    # Pass UUID text through the DB adapter: psycopg2 installations do not
    # necessarily register Python's UUID adapter, while PostgreSQL infers UUID.
    batch_uuid = str(UUID(batch_text))
    if body.get("contract_version") != CONTRACT_VERSION:
        raise IngestionError(422, "UNSUPPORTED_CONTRACT_VERSION", f"Only contract version {CONTRACT_VERSION} is supported.", batch_id=batch_text)
    if body["source"]["source_code"] != source["source_code"]:
        raise IngestionError(403, "SOURCE_MISMATCH", "source_code does not match the authenticated source.", batch_id=batch_text)
    if not isinstance(body.get("building_code"), str):
        raise IngestionError(422, "UNKNOWN_BUILDING", "building_code must identify the registered source building.", batch_id=batch_text)
    cur.execute("SELECT building_id FROM buildings WHERE building_code=%s", (body["building_code"],))
    building = cur.fetchone()
    if not building or building["building_id"] != source["building_id"]:
        raise IngestionError(422, "UNKNOWN_BUILDING", "building_code is not registered to this source.", batch_id=batch_text)
    if body.get("delivery_mode", "LIVE") not in {"LIVE", "BACKFILL"}:
        raise IngestionError(422, "SCHEMA_INVALID", "delivery_mode must be LIVE or BACKFILL.", batch_id=batch_text)
    connector_status = body.get("source", {}).get("connector_status")
    if connector_status is not None and not isinstance(connector_status, dict):
        raise IngestionError(422, "SCHEMA_INVALID", "source.connector_status must be an object.", batch_id=batch_text)
    if connector_status is not None and len(json.dumps(connector_status, separators=(",", ":")).encode("utf-8")) > MAX_OPAQUE_BYTES:
        raise IngestionError(422, "SCHEMA_INVALID", "source.connector_status exceeds 8 KiB.", batch_id=batch_text)
    connector = body.get("source", {}).get("connector")
    if isinstance(connector, dict) and connector.get("name") == REPLAY_CONNECTOR:
        raise IngestionError(422, "SCHEMA_INVALID", "source.connector.name is reserved for Core.", batch_id=batch_text)
    records = body.get("records")
    if not isinstance(records, list) or len(records) > MAX_RECORDS:
        raise IngestionError(413, "BATCH_TOO_LARGE", "records must contain no more than 5000 items.", batch_id=batch_text)
    try:
        sent_at = parse_timestamp(body.get("sent_at"), "sent_at", received_at)
    except RecordRejected as exc:
        raise IngestionError(422, exc.code, exc.message, batch_id=batch_text) from exc
    payload_hash = json_hash(body)
    cur.execute("SELECT * FROM ingestion_batches WHERE source_id=%s AND batch_id=%s", (source["source_id"], batch_uuid))
    previous = cur.fetchone()
    if previous:
        if previous["payload_sha256"].strip() != payload_hash:
            raise IngestionError(409, "BATCH_ID_REUSED", "batch_id was previously used with a different payload.", batch_id=batch_text)
        return dict(previous["response_payload"]), True

    cur.execute("""SELECT source_id FROM data_sources WHERE source_id=%s
                   AND status NOT IN ('DISABLED','ERROR') FOR UPDATE""", (source["source_id"],))
    if not cur.fetchone():
        raise IngestionError(403, "SOURCE_DISABLED", "This source is disabled.", batch_id=batch_text)
    batch_pk = _insert_batch(cur, source, batch_uuid, payload_hash, received_at, sent_at, body["source"]["connector"],
                             body.get("delivery_mode", "LIVE"), connector_status)
    response, rejected = _store_records(cur, source, body["building_code"], batch_pk, batch_text,
                                        [(record, received_at) for record in records], received_at)
    accepted_count, duplicate_count = response["counts"]["accepted"], response["counts"]["duplicate"]
    rejected_count = response["counts"]["rejected"]
    last_success_at = received_at if accepted_count + duplicate_count > 0 or not records else None
    if rejected_count:
        first_rejection = rejected[0]
        last_error = f"{first_rejection['reason_code']}: {first_rejection['message']}"[:500]
        cur.execute(
            """UPDATE data_sources
               SET last_received_at=%s, last_success_at=COALESCE(%s,last_success_at),
                   last_error_at=%s, last_error=%s
               WHERE source_id=%s""",
            (received_at, last_success_at, received_at, last_error, source["source_id"]),
        )
    else:
        cur.execute(
            """UPDATE data_sources SET last_received_at=%s, last_success_at=COALESCE(%s,last_success_at)
               WHERE source_id=%s""",
            (received_at, last_success_at, source["source_id"]),
        )
    return response, False


def replay_batch(cur, source: dict[str, Any], items: list[tuple[dict[str, Any], datetime]],
                 now: datetime) -> tuple[int, str, dict[str, int]]:
    """Records Core refused earlier, as a new batch of the same source. Each item is (record, first receipt): the time the age
    limits are measured from and the fact's received_at. The source's health columns are not touched: nothing was received."""
    batch_text = str(uuid4())
    batch_pk = _insert_batch(cur, source, batch_text, json_hash({"records": [record for record, _ in items]}), now, now,
                             {"name": REPLAY_CONNECTOR, "version": CONTRACT_VERSION}, "BACKFILL", None)
    response, _ = _store_records(cur, source, source["building_code"], batch_pk, batch_text, items, now)
    return batch_pk, batch_text, {k: response["counts"][k] for k in ("accepted", "duplicate", "rejected")}


def _insert_batch(cur, source, batch_uuid, payload_hash, received_at, sent_at, connector, delivery_mode, connector_status) -> int:
    cur.execute(
        """INSERT INTO ingestion_batches
           (source_id,batch_id,contract_version,payload_sha256,received_at,sent_at,connector_name,connector_version,
            delivery_mode,connector_status,received_count,accepted_count,duplicate_count,rejected_count,response_payload)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,0,0,0,0,'{}'::jsonb) RETURNING ingestion_batch_id""",
        (source["source_id"], batch_uuid, CONTRACT_VERSION, payload_hash, received_at, sent_at,
         connector["name"], connector["version"], delivery_mode,
         json_param(cur, connector_status) if connector_status is not None else None),
    )
    return cur.fetchone()["ingestion_batch_id"]


def _store_records(cur, source, building_code, batch_pk, batch_text, items, batch_received_at) -> tuple[dict, list[dict]]:
    """Check and store each (record, received_at), keep the refused ones, close the batch row. Returns (response, rejected)."""
    results, rejected, warnings = [], [], []
    accepted_count = duplicate_count = rejected_count = 0
    for index, (record, received_at) in enumerate(items):
        kind = record.get("record_type") if isinstance(record, dict) else None
        try:
            kind, validated, row_warnings = _validate_record(cur, source, building_code, record, received_at)
            warnings.extend({"index": index, **warning} for warning in row_warnings)
            outcome, record_id = _insert_record(cur, source, batch_pk, CONTRACT_VERSION, kind, validated, received_at)
            if outcome == "accepted":
                accepted_count += 1
            else:
                duplicate_count += 1
            result = {"index": index, "record_type": kind, "outcome": outcome.upper()}
            if record_id is not None:
                result["record_id"] = record_id
            results.append(result)
        except RecordRejected as exc:
            rejected_count += 1
            result = {"index": index, "record_type": kind, "outcome": "REJECTED",
                      "reason_code": exc.code, "message": exc.message}
            results.append(result)
            payload = record if isinstance(record, dict) else {"value": record}
            external_id = (payload.get("asset", {}).get("external_id")
                           if isinstance(payload.get("asset"), dict) else None)
            rejected.append({"record_index": index, "record_type": kind, "reason_code": exc.code,
                             "message": exc.message, "payload": payload, "external_id": external_id})

    status = "PARTIAL" if rejected_count else "ACCEPTED"
    if items and accepted_count == 0 and duplicate_count == 0:
        status = "REJECTED"
    response = {
        "batch_id": batch_text, "status": status,
        "received_at": batch_received_at.isoformat(timespec="microseconds").replace("+00:00", "Z"),
        "contract_version": CONTRACT_VERSION,
        "counts": {"received": len(items), "accepted": accepted_count,
                   "duplicate": duplicate_count, "rejected": rejected_count},
        "results": results,
        "rejected": [{"index": row["record_index"], "record_type": row["record_type"],
                      "reason_code": row["reason_code"], "message": row["message"]} for row in rejected[:100]],
        "rejected_truncated": rejected_count > 100,
        "warnings": warnings,
        "transaction": "COMMITTED",
    }
    for item in rejected:
        cur.execute(
            """INSERT INTO ingestion_rejections
               (ingestion_batch_id,source_id,external_id,record_index,record_type,reason_code,message,payload)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
            (batch_pk, source["source_id"], item["external_id"], item["record_index"], item["record_type"],
             item["reason_code"], item["message"], json_param(cur, item["payload"])),
        )
    cur.execute(
        """UPDATE ingestion_batches SET received_count=%s, accepted_count=%s, duplicate_count=%s, rejected_count=%s,
               response_payload=%s WHERE ingestion_batch_id=%s""",
        (len(items), accepted_count, duplicate_count, rejected_count, json_param(cur, response), batch_pk),
    )
    return response, rejected
