"""
Endpoints the dashboard page (static/dashboard.html) calls, built on the unified PostgreSQL schema.

  GET /dashboard/overview          system tiles + KPI cards            (page: "System status", "Key indicators")
  GET /dashboard/trends            time series for the four charts     (page: "Trends")
  GET /dashboard/equipment-health  one row per asset                   (page: "Equipment health")
  GET /alerts                      stored alerts, newest first         (page: "Alert center")
  GET /alerts/{id}                 one alert with its evidence rows

Rules of this module
  * Read-only SQL on the real tables. Nothing is invented: a metric that is not stored (e.g. access_granted) is returned
    as null and the page hides it.
  * The KPI numbers come from app.dashboard_core_pg (the existing KPI logic) so there is one definition of each KPI.
  * "Now" is the latest stored record (as_of), not the wall clock, exactly like the Day 2 pipeline.
  * Database codes are translated to the names the page uses in ONE place (SYSTEM_TO_UI / SYSTEM_FROM_UI).
"""
import logging

from fastapi import APIRouter, HTTPException, Query, Request
from psycopg import OperationalError

from app.repositories import dashboard_core_pg as core
from app.config.reference_data import SYSTEM_CODES
from app.adapters.database import db_adapter
from app.services import database_api
from app.services.analytics.use_case import (AnalyticsAuthorizationError, AnalyticsBuildingNotFound,
                                              AnalyticsDataUnavailable)

LOGGER = logging.getLogger("anzma.dashboard")

# database system code <-> name used by the page / API contract
SYSTEM_TO_UI = {"HVAC": "HVAC", "NETWORKING": "NETWORK", "ACCESS_CONTROL": "ACCESS", "CCTV": "CCTV",
                "FIRE_ALARM": "FIRE_ALARM"}
SYSTEM_FROM_UI = {v: k for k, v in SYSTEM_TO_UI.items()} | {k: k for k in SYSTEM_TO_UI}

def _system(value):
    """Accept the page's names (NETWORK, ACCESS) or the database codes (NETWORKING, ACCESS_CONTROL)."""
    if value in (None, ""):
        return None
    code = SYSTEM_FROM_UI.get(value.upper())
    if code is None:
        raise HTTPException(400, f"Unknown system_type. Allowed: {', '.join(SYSTEM_TO_UI.values())}.")
    return code


def _building_id(conn, value):
    """Compatibility helper for the parity harness; production routes use the Database API."""
    if value in (None, ""):
        return None
    row = conn.execute("SELECT building_id FROM buildings WHERE building_code=%s", (value,)).fetchone()
    if row is None:
        raise HTTPException(400, f"Unknown building_code: {value}.")
    return row["building_id"]


def _iso(moment):
    return moment.isoformat().replace("+00:00", "Z")


def _alert(r):
    return {"id": r["id"], "rule_id": r["rule_id"], "detection_method": r["detection_method"].upper(),
            "severity": r["severity"].upper(), "status": r["status"].upper(), "title": r["title"],
            "summary": r["summary"], "first_ts": _iso(r["first_ts"]), "last_ts": _iso(r["last_ts"]),
            "detected_ts": _iso(r["detected_ts"]), "incident_id": r["incident_id"],
            "asset_id": r["asset_id"], "asset_name": r["asset_name"], "zone": r["zone"],
            "system_type": SYSTEM_TO_UI[r["system"]]}



def _db_unavailable(exc: Exception) -> HTTPException:
    LOGGER.warning("dashboard database error: %s", type(exc).__name__)  # driver text can carry credentials
    return HTTPException(503, "Database unavailable")


def create_router(open_ro=core.open_readonly, get_alert_detail=database_api.get_alert_detail,
                  get_alert_page=database_api.get_alert_page, analytics_use_case=None,
                  get_dashboard_overview=database_api.get_dashboard_overview,
                  get_dashboard_trends=database_api.get_dashboard_trends):
    router = APIRouter(tags=["Dashboard page"])

    # ------------------------------------------------------------------ overview
    @router.get("/dashboard/overview", summary="System tiles and KPI cards")
    def overview(request: Request, hours: int = Query(24), system_type: str | None = Query(None),
                 building: str | None = Query(None)):
        code = _system(system_type)
        try:
            authorization = getattr(request.state, "authorization", None)
            if analytics_use_case is not None:
                return analytics_use_case.dashboard_overview(hours, system_code=code, building_code=building,
                                                             authorization=authorization)
            if authorization is not None:
                raise HTTPException(503, "Scoped dashboard analytics are temporarily unavailable")
            return get_dashboard_overview(hours, code, building)
        except AnalyticsAuthorizationError as exc:
            raise HTTPException(403, detail={"code": exc.code, "message": str(exc)}) from exc
        except AnalyticsBuildingNotFound as exc:
            raise HTTPException(400, str(exc)) from exc
        except core.NoDataError as exc:
            raise HTTPException(503, str(exc))
        except core.DashboardError as exc:
            raise HTTPException(400, str(exc))
        except db_adapter.DatabaseUnavailable as exc:
            raise _db_unavailable(exc) from exc
        except OperationalError as exc:
            raise _db_unavailable(exc)

    # ------------------------------------------------------------------ trends
    @router.get("/dashboard/trends", summary="Time series for the charts")
    def trends(request: Request, hours: int = Query(24), system_type: str | None = Query(None),
               building: str | None = Query(None)):
        code = _system(system_type)
        try:
            authorization = getattr(request.state, "authorization", None)
            if analytics_use_case is not None:
                return analytics_use_case.dashboard_trends(hours, system_code=code, building_code=building,
                                                           authorization=authorization)
            if authorization is not None:
                raise HTTPException(503, "Scoped dashboard analytics are temporarily unavailable")
            return get_dashboard_trends(hours, code, building)
        except AnalyticsAuthorizationError as exc:
            raise HTTPException(403, detail={"code": exc.code, "message": str(exc)}) from exc
        except AnalyticsBuildingNotFound as exc:
            raise HTTPException(400, str(exc)) from exc
        except core.NoDataError as exc:
            raise HTTPException(503, str(exc))
        except core.DashboardError as exc:
            raise HTTPException(400, str(exc))
        except db_adapter.DatabaseUnavailable as exc:
            raise _db_unavailable(exc) from exc
        except OperationalError as exc:
            raise _db_unavailable(exc)
    # ------------------------------------------------------------------ equipment health
    @router.get("/dashboard/equipment-health", summary="One row per asset")
    def equipment_health(request: Request, hours: int = Query(24), system_type: str | None = Query(None),
                         building: str | None = Query(None)):
        code = _system(system_type)
        if analytics_use_case is None:
            raise HTTPException(503, "Equipment health analytics are temporarily unavailable")
        try:
            result = analytics_use_case.equipment_health(
                hours, system_code=code, building_code=building,
                authorization=getattr(request.state, "authorization", None))
        except AnalyticsAuthorizationError as exc:
            raise HTTPException(403, detail={"code": exc.code, "message": str(exc)}) from exc
        except AnalyticsBuildingNotFound as exc:
            raise HTTPException(400, str(exc)) from exc
        except AnalyticsDataUnavailable as exc:
            raise HTTPException(503, str(exc)) from exc
        except db_adapter.DatabaseUnavailable as exc:
            raise _db_unavailable(exc) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

        start, last, rows = result["start"], result["last"], result["items"]
        items = [{"asset_id": row["asset_id"], "name": row["name"],
                  "system_type": SYSTEM_TO_UI[row["system"]], "building": row["building"],
                  "floor": row["floor"], "zone": row["zone"], "status": row["status"],
                  "reason": row["reason"], "events": row["events"], "faults": row["faults"],
                  "warnings": row["warnings"], "criticals": row["criticals"],
                  "active_criticals": row["active_criticals"],
                  "last_seen": _iso(row["last_seen"]) if row["last_seen"] else None} for row in rows]
        rank = {"CRITICAL": 0, "WARNING": 1, "UNKNOWN": 2, "OK": 3}
        items.sort(key=lambda item: (rank[item["status"]], item["system_type"], item["name"]))
        return {"window": {"from": _iso(start), "to": _iso(last), "hours": hours}, "items": items}

    # ------------------------------------------------------------------ alerts
    @router.get("/alerts", summary="Stored alerts, newest first")
    def list_alerts(limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
                    severity: str | None = Query(None), system_type: str | None = Query(None),
                    status: str | None = Query(None), building: str | None = Query(None)):
        code = _system(system_type)
        if severity and severity.lower() not in ("info", "warning", "critical"):
            raise HTTPException(400, "severity must be INFO, WARNING or CRITICAL.")
        if status and status.lower() not in ("open", "acknowledged", "resolved"):
            raise HTTPException(400, "status must be OPEN, ACKNOWLEDGED or RESOLVED.")
        try:
            page = get_alert_page(limit, offset, severity.lower() if severity else None, code,
                                  status.lower() if status else None, building)
        except db_adapter.DatabaseUnavailable as exc:
            raise _db_unavailable(exc)
        if page is None:
            raise HTTPException(400, f"Unknown building_code: {building}.")
        total, rows = page
        return {"count": total, "limit": limit, "offset": offset, "items": [_alert(r) for r in rows]}

    @router.get("/alerts/{alert_id}", summary="One alert with its stored evidence")
    def get_alert(alert_id: int):
        try:
            detail = get_alert_detail(alert_id)
        except db_adapter.DatabaseUnavailable as exc:
            raise _db_unavailable(exc)
        if detail is None:
            raise HTTPException(404, "Alert not found")
        return {**_alert(detail), "evidence": detail["evidence"], "explanation": detail["explanation"],
                "explanation_source": detail["explanation_source"]}

    return router
