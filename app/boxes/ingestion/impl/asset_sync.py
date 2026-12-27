"""``sync_assets``: Core assets, locations and links from a source's discovered devices, in one transaction.

A link can never be updated or deleted (migration 015), so a device that is not clearly right is refused, never repaired or guessed.
"""
from __future__ import annotations

import hashlib
import logging
import re
from collections import Counter
from typing import Any, Sequence

from app.boxes.config.api import SYSTEM_CODES
from app.boxes.db import api as db_api
from app.boxes.db.api import INTEGRITY_ERRORS, OPERATIONAL_ERRORS, ConnectionProvider, DbUnavailable
from app.boxes.ingestion.errors import IngestionError

logger = logging.getLogger("anzma.ingestion")
MAX_DEVICES = 50_000                    # one discovery run is never larger
_MAX_FLOOR = 2**31 - 1                  # locations.floor is INTEGER
_SOURCE_CODE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")   # the CHECK of data_sources.source_code (006)
_COUNTS = ("created", "renamed", "moved", "unchanged", "linked_by_hand", "category_changed", "refused")


def _text(value: Any, limit: int, *, optional: bool = False) -> bool:
    if value is None:
        return optional
    return isinstance(value, str) and len(value) <= limit and (optional or bool(value.strip())) and value.isprintable()


def _valid(d: Any) -> bool:
    return (isinstance(d, dict) and _text(d.get("external_id"), 128) and _text(d.get("name"), 2048, optional=True)
            and _text(d.get("asset_type"), 2048) and d.get("category") in SYSTEM_CODES
            and _text(d.get("building"), 128, optional=True) and type(d.get("floor")) is int and 0 <= d["floor"] <= _MAX_FLOOR
            and _text(d.get("room"), 128, optional=True))


def _location(cur, building_id: int, d: dict) -> int | None:
    """The location for a device, made when absent; None = the name is in use on another floor."""
    building, room = (d.get("building") or "").strip(), (d.get("room") or "").strip()
    name = " / ".join(p for p in (f"B{building}" if building else "", f"F{d['floor']}", room) if p)
    found = db_api.asset_sync_locations(cur, building_id, name)
    if not found:
        return db_api.insert_location(cur, building_id, d["floor"], name)
    return next((r["location_id"] for r in found if r["floor"] == d["floor"]), None)


def _device(cur, source: dict, d: dict, origin: str, counts: Counter) -> tuple[str, str | None]:
    """(outcome, reason) of one valid device."""
    ext = d["external_id"]
    name = d["name"] if (d.get("name") or "").strip() else ext
    current = db_api.asset_sync_mapping(cur, source["source_id"], ext)
    if current and current["origin"] == "manual":
        counts["linked_by_hand"] += 1
        return "skipped", "linked_by_hand"
    if not current and db_api.asset_code_in_building(cur, source["building_id"], ext):   # it may be that asset: a person links it
        counts["refused"] += 1
        return "refused", "asset_code_exists"
    location_id = _location(cur, source["building_id"], d)
    if location_id is None:
        counts["refused"] += 1
        return "refused", "location_name_used"
    if not current:
        code = f"D{source['source_id']}-{hashlib.sha256(ext.encode()).hexdigest()[:16]}"
        asset_id = db_api.insert_discovered_asset(cur, code, name, d["asset_type"], d["category"], location_id)
        db_api.insert_discovered_mapping(cur, source["source_id"], ext, asset_id, origin)
        counts["created"] += 1
        return "created", None
    reason = None
    if current["category"] != d["category"]:   # past events belong to the old system: reported, not applied
        counts["category_changed"] += 1
        reason = "category_changed"
    renamed, moved = current["name"] != name, current["location_id"] != location_id
    if not (renamed or moved):
        counts["unchanged"] += 1
        return "unchanged", reason
    db_api.update_discovered_asset(cur, current["asset_id"], name, location_id)
    counts["renamed"] += renamed
    counts["moved"] += moved
    return "updated", reason


def sync_assets(db: ConnectionProvider, source_code: str, devices: Sequence[dict], *, test_data: bool,
                user_id: int | None = None) -> dict:
    if not (isinstance(source_code, str) and _SOURCE_CODE.fullmatch(source_code)):
        raise IngestionError(422, "SOURCE_CODE_INVALID", "source_code is not a valid source code.")
    if type(test_data) is not bool:
        raise IngestionError(422, "TEST_DATA_INVALID", "test_data must be true or false.")
    if user_id is not None and (type(user_id) is not int or user_id < 1):
        raise IngestionError(422, "USER_ID_INVALID", "The user id must be a whole number, 1 or more.")
    if len(devices) > MAX_DEVICES:
        raise IngestionError(422, "TOO_MANY_DEVICES", f"At most {MAX_DEVICES} devices per call.")
    try:
        conn = db.connection()
        try:   # closing without the commit rolls everything back
            with conn.cursor() as cur:
                if not db_api.asset_sync_schema_ready(cur):
                    raise IngestionError(503, "ASSET_SYNC_SCHEMA_NOT_APPLIED", "Apply database migrations up to 034.")
                source = db_api.asset_sync_source(cur, source_code)
                if source is None:
                    raise IngestionError(404, "SOURCE_NOT_FOUND", "Source was not found.")
                if source["status"] in {"DISABLED", "ERROR"}:
                    raise IngestionError(403, "SOURCE_DISABLED", "This source is disabled.")
                db_api.lock_asset_sync(cur, test_data)
                # test and live assets never sit side by side; both checks hold until the commit
                if test_data and (db_api.live_discovery_run_exists(cur) or db_api.has_links(cur, "discovery")):
                    raise IngestionError(409, "LIVE_DATA_PRESENT", "Test data cannot create assets: live discovery data exists.")
                if not test_data and db_api.has_links(cur, "discovery_test"):
                    raise IngestionError(409, "TEST_DATA_PRESENT", "This database holds assets made from test data.")
                if not db_api.source_has_run(cur, source["source_id"], test_data):   # the flag must match what was discovered
                    raise IngestionError(409, "NO_MATCHING_RUN", "The source has no discovery run of this kind of data.")
                ids = Counter(d["external_id"] for d in devices if _valid(d))
                counts, out = Counter(dict.fromkeys(_COUNTS, 0)), []
                for d in devices:
                    ext = d.get("external_id") if isinstance(d, dict) else None
                    if not _valid(d) or ids[ext] > 1:
                        counts["refused"] += 1
                        outcome, reason = "refused", "invalid_input" if not _valid(d) else "duplicate_external_id"
                    else:
                        outcome, reason = _device(cur, source, d, "discovery_test" if test_data else "discovery", counts)
                    out.append({"external_id": ext, "outcome": outcome, "reason": reason})
                changed = {k: counts[k] for k in ("created", "renamed", "moved")}
                if any(changed.values()):
                    db_api.insert_connector_setup_audit(cur, source["source_id"], "discovery_asset_sync", {
                        "source_code": source_code, "test_data": test_data, **changed, **({} if user_id is None else {"user_id": user_id})})
            conn.commit()
        finally:
            conn.close()
    except INTEGRITY_ERRORS as exc:   # someone else wrote the same row in between
        logger.warning("asset sync conflict: %s", type(exc).__name__)
        raise IngestionError(409, "ASSET_SYNC_CONFLICT", "The data changed during the sync; run it again.", retryable=True) from None
    except (*OPERATIONAL_ERRORS, DbUnavailable) as exc:   # includes the lock timeout
        logger.warning("asset sync database error: %s", type(exc).__name__)
        raise IngestionError(503, "SERVICE_UNAVAILABLE", "Database is unavailable; run the sync again.", retryable=True) from None
    return {"source_code": source_code, "devices": out, "counts": dict(counts)}
