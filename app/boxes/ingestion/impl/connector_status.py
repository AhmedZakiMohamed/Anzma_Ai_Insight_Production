"""Read-only connector status and mapping review (G2), shaped from stored rows. No writes, no secret: a source's error text is
reduced to its reason-code category, and inventory ``metadata`` is never returned. Building scope is applied in SQL by the caller's
``building_ids`` (None = every building), never by filtering after the fact."""
from __future__ import annotations

import re
from typing import Any, Collection

from app.boxes.db import api as db_api
from app.boxes.ingestion.errors import IngestionError

EVIDENCE_ORIGINS = ("live_customer_site", "lab_restored_backup")
REVIEW_STATUS = {"all": None, "mapped": True, "unmapped": False}
MAX_REVIEW_LIMIT = 500
_CATEGORY = re.compile(r"([A-Z][A-Z0-9_]{0,63}):")   # batches.py stores last_error as "REASON_CODE: message"


def iso(value: Any) -> str | None:
    return value.isoformat().replace("+00:00", "Z") if hasattr(value, "isoformat") else value


def error_category(last_error: str | None) -> str | None:
    if last_error is None:
        return None
    found = _CATEGORY.match(last_error)
    return found.group(1) if found else "UNKNOWN"


def _split(total: int, mapped: int) -> dict[str, int]:
    return {"total": total, "mapped": mapped, "unmapped": total - mapped}


def _inventory(cur, source_id: int, origin: str) -> dict[str, Any] | None:
    snap = db_api.latest_snapshot(cur, source_id, origin)
    if snap is None:
        return None
    counts = db_api.mapping_counts(cur, source_id, snap["snapshot_pk"])
    return {"snapshot_id": snap["snapshot_id"], "generated_at": iso(snap["generated_at"]), "scope": snap["scope"],
            "authority": snap["authority"], "complete": snap["complete"],
            "coverage": {"local": snap["local_coverage"], "site": snap["site_coverage"]},
            "assets": _split(counts["assets"], counts["assets_mapped"]),
            "points": _split(counts["points"], counts["points_mapped"])}


def _status(cur, row: dict[str, Any]) -> dict[str, Any]:
    liveness = None if row["liveness_state"] is None else {
        "state": row["liveness_state"], "reason_code": row["liveness_reason_code"],
        "evaluated_at": iso(row["liveness_evaluated_at"]), "age_seconds": row["liveness_age_seconds"]}
    return {"source_code": row["source_code"], "building_code": row["building_code"],
            "adapter": {"name": row["connector_name"], "version": row["connector_version"],
                        "capabilities": row["capabilities"]},
            "status": row["status"], "enabled": row["status"] not in ("DISABLED", "ERROR"),
            "last_received_at": iso(row["last_received_at"]), "last_success_at": iso(row["last_success_at"]),
            "last_error_at": iso(row["last_error_at"]), "last_error_category": error_category(row["last_error"]),
            "liveness": liveness,
            "inventory": {origin: _inventory(cur, row["source_id"], origin) for origin in EVIDENCE_ORIGINS}}


def ensure_schema(cur) -> None:
    if not (db_api.manifests_schema_ready(cur) and db_api.inventory_schema_ready(cur)):
        raise IngestionError(503, "CONNECTOR_SCHEMA_NOT_APPLIED", "Apply database migrations 025 and 026 before using connector status.",
                             retryable=False)


def source_status(cur, building_ids: Collection[int] | None, source_code: str | None = None) -> list[dict[str, Any]]:
    ensure_schema(cur)
    return [_status(cur, row) for row in db_api.source_status_rows(cur, building_ids, source_code)]


def mapping_review(cur, source_code: str, building_ids: Collection[int] | None, evidence_origin: str, status: str,
                   limit: int, offset: int) -> dict[str, Any]:
    if evidence_origin not in EVIDENCE_ORIGINS:
        raise IngestionError(422, "EVIDENCE_ORIGIN_INVALID", "evidence_origin must be live_customer_site or lab_restored_backup.")
    if status not in REVIEW_STATUS:
        raise IngestionError(422, "STATUS_INVALID", "status must be all, mapped or unmapped.")
    if not 1 <= limit <= MAX_REVIEW_LIMIT or offset < 0:
        raise IngestionError(422, "PAGINATION_INVALID", f"limit must be 1-{MAX_REVIEW_LIMIT} and offset 0 or more.")
    ensure_schema(cur)
    rows = db_api.source_status_rows(cur, building_ids, source_code)
    if not rows:   # unknown and out-of-scope look the same: no existence oracle
        raise IngestionError(404, "SOURCE_NOT_FOUND", "The source was not found.")
    source_id = rows[0]["source_id"]
    out = {"source_code": source_code, "building_code": rows[0]["building_code"], "evidence_origin": evidence_origin,
           "read_only": True, "status": status, "limit": limit, "offset": offset, "snapshot": None,
           "assets": _split(0, 0), "points": _split(0, 0), "total": 0, "next_offset": None, "items": []}
    snap = db_api.latest_snapshot(cur, source_id, evidence_origin)
    if snap is None:
        return out
    counts = db_api.mapping_counts(cur, source_id, snap["snapshot_pk"])
    total, page = db_api.mapping_review_points(cur, source_id, snap["snapshot_pk"], REVIEW_STATUS[status], limit, offset)
    out.update(snapshot={"snapshot_id": snap["snapshot_id"], "generated_at": iso(snap["generated_at"]),
                         "scope": snap["scope"], "authority": snap["authority"], "complete": snap["complete"],
                         "coverage": {"local": snap["local_coverage"], "site": snap["site_coverage"]}},
               assets=_split(counts["assets"], counts["assets_mapped"]),
               points=_split(counts["points"], counts["points_mapped"]), total=total,
               next_offset=offset + len(page) if offset + len(page) < total else None,
               items=[{"point_id": r["point_id"], "name": r["name"], "data_type": r["data_type"], "unit": r["unit"],
                       "source_device_id": r["asset_external_id"], "mapped": r["asset_code"] is not None,
                       "device": None if r["asset_code"] is None else
                       {"asset_code": r["asset_code"], "name": r["asset_name"], "system": r["system_code"]}}
                      for r in page])
    return out
