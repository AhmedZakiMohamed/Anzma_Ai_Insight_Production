"""Authenticated, read-only HTTP views over the persisted E3/E4 freshness snapshots."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.api.operational_response_models import DataGapsResponse, FreshnessResponse, LivenessResponse
from app.boxes.alerts.api import AlertsAPI
from app.boxes.config.api import snapshot_max_age_seconds
from app.boxes.db.api import (DataGapCauseChange, DataGapRow, DbUnavailable, FreshnessCountRow, FreshnessRow, SnapshotRow,
                              SourceLivenessRow)
from app.boxes.identity.api import rbac


LOGGER = logging.getLogger("anzma.freshness")
MAX_LIMIT = 500
MAX_CONNECTOR_STATUS_BYTES = 8 * 1024
FRESHNESS_STATES = {"FRESH", "STALE", "MISSING", "UNKNOWN"}
LIVENESS_STATES = {"ALIVE", "SILENT", "UNKNOWN", "DISABLED"}
GAP_CAUSES = {"UNKNOWN", "NO_DATA", "SOURCE_SUSPECTED"}
GAP_STATUSES = {"open", "closed", "all"}


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("persisted timestamps must be timezone-aware")
    return value.astimezone(timezone.utc).isoformat(timespec="auto").replace("+00:00", "Z")


def _pagination(limit: int, offset: int) -> None:
    if not 1 <= limit <= MAX_LIMIT:
        raise HTTPException(400, f"limit must be between 1 and {MAX_LIMIT}.")
    if offset < 0:
        raise HTTPException(400, "offset must be zero or greater.")


def _choice(value: str | None, allowed: set[str], field: str) -> str | None:
    if value is None:
        return None
    normalized = value.strip().upper()
    if normalized not in allowed:
        raise HTTPException(400, f"Invalid {field} filter.")
    return normalized


def _since(value: str | None) -> datetime | None:
    if value is None:
        return None
    try:
        result = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    except ValueError as exc:
        raise HTTPException(400, "since must be an RFC 3339 timestamp with a timezone.") from exc
    if result.tzinfo is None or result.utcoffset() is None:
        raise HTTPException(400, "since must include a timezone.")
    return result.astimezone(timezone.utc)


def _snapshot_from_row(row: SnapshotRow, now: datetime) -> dict[str, Any]:
    evaluated_at = max((value for value in (row["series_at"], row["source_at"]) if value is not None), default=None)
    if evaluated_at is None:
        return {"evaluated_at": None, "evaluation_age_seconds": None, "snapshot_stale": True}
    age = max(0, int((now - evaluated_at).total_seconds()))
    return {"evaluated_at": _iso(evaluated_at), "evaluation_age_seconds": age,
            "snapshot_stale": age > snapshot_max_age_seconds()}


def _filter_sql(filters: list[tuple[str, Any]], alias: str, fields: dict[str, str]) -> tuple[str, list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    for key, value in filters:
        if value is not None:
            clauses.append(f"{fields[key]}=%s")
            params.append(value)
    return (" AND ".join(clauses) if clauses else "TRUE", params)


def _connector_status(value: Any) -> tuple[Any, bool]:
    if value is None:
        return None, False
    try:
        payload = json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (TypeError, ValueError):
        LOGGER.warning("Omitting unreadable connector_status from freshness response.")
        return None, True
    if len(payload) > MAX_CONNECTOR_STATUS_BYTES:
        LOGGER.warning("Omitting oversized connector_status from freshness response.")
        return None, True
    return value, False


def _system_filter(system_type: str | None) -> dict[str, str]:
    """The system filter the scope middleware checked, normalized the same way (one owner: rbac)."""
    code = rbac.normalize_system(system_type)
    return {"system_type_code": code} if code else {}


def _http_db_error(exc: Exception) -> HTTPException:
    LOGGER.warning("freshness database error: %s", type(exc).__name__)  # driver text can carry credentials
    return HTTPException(503, "Database unavailable")


def create_router(alerts: AlertsAPI, clock=lambda: datetime.now(timezone.utc)):
    router = APIRouter(prefix="/api/v1", tags=["Freshness (read-only)"])

    @router.get("/freshness", summary="Persisted series freshness", response_model=FreshnessResponse)
    def freshness(
        building: str | None = None,
        building_code: str | None = None,
        source_code: str | None = None,
        asset_code: str | None = None,
        metric_code: str | None = None,
        state: str | None = None,
        system_type: str | None = None,
        limit: int = Query(100),
        offset: int = Query(0),
    ):
        _pagination(limit, offset)
        selected_state = _choice(state, FRESHNESS_STATES, "state")
        if building in (None, ""):
            selected_building = building_code
            validate_building = False
        else:
            if building_code not in (None, "", building):
                raise HTTPException(400, "building and building_code filters must match.")
            selected_building = building
            validate_building = True
        try:
            result = alerts.freshness_page(selected_building, source_code, asset_code, metric_code,
                                        selected_state, limit, offset, validate_building,
                                        **_system_filter(system_type))
        except DbUnavailable as exc:
            raise _http_db_error(exc) from exc
        if result is None:
            raise HTTPException(400, f"Unknown building_code: {selected_building}.")
        snapshot_row: SnapshotRow
        total: int
        counts: list[FreshnessCountRow]
        rows: list[FreshnessRow]
        snapshot_row, total, counts, rows = result
        snapshot = _snapshot_from_row(snapshot_row, clock().astimezone(timezone.utc))
        items = []
        for row in rows:
            open_gap = None
            if row["open_gap_start"] is not None:
                open_gap = {"gap_start": _iso(row["open_gap_start"]), "detected_at": _iso(row["open_gap_detected_at"]),
                            "expected_interval_seconds": row["open_gap_expected_interval"],
                            "opened_in_work_hours": row["open_gap_opened_in_work_hours"], "cause": row["open_gap_cause"]}
            items.append({"building_code": row["building_code"], "source_code": row["source_code"],
                          "asset_code": row["asset_code"], "record_kind": row["record_kind"],
                          "metric_code": row["metric_code"], "event_type": row["event_type"],
                          "freshness": row["freshness"], "last_observed_at": _iso(row["last_observed_at"]),
                          "last_received_at": _iso(row["last_received_at"]), "age_seconds": row["age_seconds"],
                          "expected_interval_seconds": row["expected_interval_seconds"],
                          "evaluated_at": _iso(row["evaluated_at"]), "open_gap": open_gap})
        state_counts = {name: 0 for name in sorted(FRESHNESS_STATES)}
        state_counts.update({row["freshness"]: row["count"] for row in counts})
        next_offset = offset + len(items) if offset + len(items) < total else None
        return {**snapshot, "state_counts": state_counts, "limit": limit, "offset": offset, "total": total,
                "next_offset": next_offset, "items": items}

    @router.get("/sources/liveness", summary="Persisted source liveness and separate diagnostics", response_model=LivenessResponse)
    def source_liveness(
        building: str | None = None,
        building_code: str | None = None,
        source_code: str | None = None,
        state: str | None = None,
        limit: int = Query(100),
        offset: int = Query(0),
    ):
        _pagination(limit, offset)
        selected_state = _choice(state, LIVENESS_STATES, "state")
        if building in (None, ""):
            selected_building = building_code
            validate_building = False
        else:
            if building_code not in (None, "", building):
                raise HTTPException(400, "building and building_code filters must match.")
            selected_building = building
            validate_building = True
        try:
            result = alerts.source_liveness_page(selected_building, source_code, selected_state, limit, offset,
                                       validate_building)
        except DbUnavailable as exc:
            raise _http_db_error(exc) from exc
        if result is None:
            raise HTTPException(400, f"Unknown building_code: {selected_building}.")
        snapshot_row: SnapshotRow
        total: int
        rows: list[SourceLivenessRow]
        snapshot_row, total, rows = result
        snapshot = _snapshot_from_row(snapshot_row, clock().astimezone(timezone.utc))
        items = []
        for row in rows:
            connector_status, omitted = _connector_status(row["connector_status"])
            last_error = row["last_error"]
            truncated = last_error is not None and len(last_error) > 500
            items.append({"building_code": row["building_code"], "source_code": row["source_code"],
                          "state": row["state"], "reason_code": row["reason_code"],
                          "reason_message": row["reason_message"], "evaluated_at": _iso(row["evaluated_at"]),
                          "last_received_at": _iso(row["last_received_at"]), "age_seconds": row["age_seconds"],
                          "expected_interval_seconds": row["expected_interval_seconds"],
                          "active_series_count": row["active_series_count"],
                          "stale_series_count": row["stale_series_count"],
                          "missing_series_count": row["missing_series_count"], "mass_stale": row["mass_stale"],
                          "last_success_at": _iso(row["last_success_at"]), "last_error_at": _iso(row["last_error_at"]),
                          "last_error": last_error[:500] if truncated else last_error,
                          "last_error_truncated": truncated, "connector_status": connector_status,
                          "connector_status_omitted": omitted})
        next_offset = offset + len(items) if offset + len(items) < total else None
        return {**snapshot, "limit": limit, "offset": offset, "total": total,
                "next_offset": next_offset, "items": items}

    @router.get("/data-gaps", summary="Persisted data-gap evidence and cause history", response_model=DataGapsResponse)
    def data_gaps(
        status: str = "open",
        cause: str | None = None,
        building: str | None = None,
        building_code: str | None = None,
        source_code: str | None = None,
        asset_code: str | None = None,
        since: str | None = None,
        system_type: str | None = None,
        limit: int = Query(100),
        offset: int = Query(0),
    ):
        _pagination(limit, offset)
        selected_status = status.strip().lower()
        if selected_status not in GAP_STATUSES:
            raise HTTPException(400, "status must be open, closed, or all.")
        selected_cause = _choice(cause, GAP_CAUSES, "cause")
        since_time = _since(since)
        if building in (None, ""):
            selected_building = building_code
            validate_building = False
        else:
            if building_code not in (None, "", building):
                raise HTTPException(400, "building and building_code filters must match.")
            selected_building = building
            validate_building = True
        try:
            result = alerts.data_gap_page(selected_building, source_code, asset_code, selected_cause,
                                       since_time, selected_status, limit, offset, validate_building,
                                       **_system_filter(system_type))
        except DbUnavailable as exc:
            raise _http_db_error(exc) from exc
        if result is None:
            raise HTTPException(400, f"Unknown building_code: {selected_building}.")
        rows: list[DataGapRow]
        total: int
        history_rows: list[DataGapCauseChange]
        rows, total, history_rows = result
        histories: dict[int, list[dict[str, Any]]] = {}
        for entry in history_rows:
            histories.setdefault(entry["gap_id"], []).append({"old_cause": entry["old_cause"],
                "new_cause": entry["new_cause"], "changed_at": _iso(entry["changed_at"])})
        items = [{"building_code": row["building_code"], "source_code": row["source_code"],
                  "asset_code": row["asset_code"], "record_kind": row["record_kind"],
                  "metric_code": row["metric_code"], "event_type": row["event_type"],
                  "gap_start": _iso(row["gap_start"]), "gap_end": _iso(row["gap_end"]),
                  "detected_at": _iso(row["detected_at"]),
                  "expected_interval_seconds": row["expected_interval_seconds"],
                  "opened_in_work_hours": row["opened_in_work_hours"], "cause": row["cause"],
                  "cause_updated_at": _iso(row["cause_updated_at"]), "closed_by": row["closed_by"],
                  "closed_at": _iso(row["closed_at"]), "last_evaluated_at": _iso(row["last_evaluated_at"]),
                  "cause_history": histories.get(row["gap_id"], [])} for row in rows]
        next_offset = offset + len(items) if offset + len(items) < total else None
        return {"status": selected_status, "limit": limit, "offset": offset, "total": total,
                "next_offset": next_offset, "items": items}

    return router
