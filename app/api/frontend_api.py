"""
Endpoints the dashboard page (static/dashboard.html) calls. The routes only translate requests and map the boxes' typed errors
to HTTP; the reads are the Dashboards box (``/dashboard/*``) and the Alerts box (``/alerts*``).

  GET /dashboard/filters           building / system filter options    (page: filter bar)
  GET /dashboard/summary           KPI summary for a time range
  GET /dashboard/overview          system tiles + KPI cards            (page: "System status", "Key indicators")
  GET /dashboard/trends            time series for the four charts     (page: "Trends")
  GET /dashboard/equipment-health  one row per asset                   (page: "Equipment health")
  GET /alerts                      stored alerts, newest first         (page: "Alert center")
  GET /alerts/{id}                 one alert with its evidence rows

Rules of this module
  * Nothing is invented: a metric that is not stored (e.g. access_granted) is returned as null and the page hides it.
  * "Now" is the latest stored record (as_of), not the wall clock, exactly like the Day 2 pipeline.
  * Database codes are translated to the names the page uses in ONE place (SYSTEM_TO_UI / SYSTEM_FROM_UI, owned by the
    Dashboards box).
"""
import logging

from fastapi import APIRouter, HTTPException, Query, Request

from app.api.operational_response_models import (AlertDetailResponse, AlertListResponse, DashboardViewEquipmentHealthResponse,
                                                 DashboardViewFiltersResponse, DashboardViewOverviewResponse,
                                                 DashboardViewSummaryResponse, DashboardViewTrendsResponse)
from app.boxes.alerts.api import AlertsAPI, alert_view
from app.boxes.dashboards.api import (SYSTEM_FROM_UI, SYSTEM_TO_UI, DashboardsAPI, DashboardsAuthorizationError,
                                      DashboardsBuildingNotFound, DashboardsInvalid, DashboardsNoData,
                                      DashboardsUnavailable)
from app.boxes.db.api import DbUnavailable

LOGGER = logging.getLogger("anzma.dashboard")


def _system(value):
    """Accept the page's names (NETWORK, ACCESS) or the database codes (NETWORKING, ACCESS_CONTROL)."""
    if value in (None, ""):
        return None
    code = SYSTEM_FROM_UI.get(value.upper())
    if code is None:
        raise HTTPException(400, f"Unknown system_type. Allowed: {', '.join(SYSTEM_TO_UI.values())}.")
    return code


_alert = alert_view   # kept under its old name: the alert-center tests import it


def _db_unavailable(exc: Exception) -> HTTPException:
    LOGGER.warning("dashboard database error: %s", type(exc).__name__)  # driver text can carry credentials
    return HTTPException(503, "Database unavailable")


def _http(exc: Exception) -> HTTPException:
    """The status each dashboard box error has always had on these routes (NoData before its parent Invalid)."""
    if isinstance(exc, DashboardsAuthorizationError):
        return HTTPException(403, detail={"code": exc.code, "message": str(exc)})
    if isinstance(exc, DashboardsNoData):
        return HTTPException(503, str(exc))
    if isinstance(exc, DashboardsInvalid):   # includes DashboardsBuildingNotFound
        return HTTPException(400, str(exc))
    return _db_unavailable(exc)


_BOX_ERRORS = (DashboardsAuthorizationError, DashboardsBuildingNotFound, DashboardsInvalid, DashboardsNoData,
               DashboardsUnavailable)


def create_router(alerts: AlertsAPI, dashboards: DashboardsAPI):
    router = APIRouter()
    page = ["Dashboard page"]       # every route but /dashboard/filters and /dashboard/summary (never tagged)

    @router.get("/dashboard/filters", response_model=DashboardViewFiltersResponse)
    def dashboard_filters(request: Request):
        try:
            return dashboards.filter_options(getattr(request.state, "authorization", None))
        except DashboardsNoData as exc:
            raise HTTPException(status_code=503, detail=str(exc))
        except DashboardsUnavailable as exc:
            raise _db_unavailable(exc)

    @router.get("/dashboard/summary", response_model=DashboardViewSummaryResponse)
    def dashboard_summary(
        request: Request,
        system_type: str | None = Query(default=None),
        building_id: int | None = Query(default=None),
        start_time: str | None = Query(default=None),
        end_time: str | None = Query(default=None),
    ):
        try:
            return dashboards.summary(system_type=system_type, building_id=building_id,
                                      start_time=start_time, end_time=end_time,
                                      authorization=getattr(request.state, "authorization", None))
        except DashboardsAuthorizationError as exc:
            raise _http(exc) from exc
        except (DashboardsInvalid, ValueError) as exc:   # DashboardsNoData is a DashboardsInvalid: 400 here, as before
            raise HTTPException(status_code=400, detail=str(exc))
        except DashboardsUnavailable as exc:
            raise _db_unavailable(exc)

    # ------------------------------------------------------------------ overview
    @router.get("/dashboard/overview", summary="System tiles and KPI cards", tags=page, response_model=DashboardViewOverviewResponse)
    def overview(request: Request, hours: int = Query(24), system_type: str | None = Query(None),
                 building: str | None = Query(None)):
        code = _system(system_type)
        try:
            return dashboards.overview(hours, system_code=code, building_code=building,
                                       authorization=getattr(request.state, "authorization", None))
        except _BOX_ERRORS as exc:
            raise _http(exc) from exc

    # ------------------------------------------------------------------ trends
    @router.get("/dashboard/trends", summary="Time series for the charts", tags=page, response_model=DashboardViewTrendsResponse)
    def trends(request: Request, hours: int = Query(24), system_type: str | None = Query(None),
               building: str | None = Query(None)):
        code = _system(system_type)
        try:
            return dashboards.trends(hours, system_code=code, building_code=building,
                                     authorization=getattr(request.state, "authorization", None))
        except _BOX_ERRORS as exc:
            raise _http(exc) from exc

    # ------------------------------------------------------------------ equipment health
    @router.get("/dashboard/equipment-health", summary="One row per asset", tags=page,
                response_model=DashboardViewEquipmentHealthResponse)
    def equipment_health(request: Request, hours: int = Query(24), system_type: str | None = Query(None),
                         building: str | None = Query(None)):
        code = _system(system_type)
        try:
            return dashboards.equipment_health(hours, system_code=code, building_code=building,
                                               authorization=getattr(request.state, "authorization", None))
        except _BOX_ERRORS as exc:
            raise _http(exc) from exc

    # ------------------------------------------------------------------ alerts
    @router.get("/alerts", summary="Stored alerts, newest first", tags=page, response_model=AlertListResponse)
    def list_alerts(limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
                    severity: str | None = Query(None), system_type: str | None = Query(None),
                    status: str | None = Query(None), building: str | None = Query(None)):
        code = _system(system_type)
        if severity and severity.lower() not in ("info", "warning", "critical"):
            raise HTTPException(400, "severity must be INFO, WARNING or CRITICAL.")
        if status and status.lower() not in ("open", "acknowledged", "resolved"):
            raise HTTPException(400, "status must be OPEN, ACKNOWLEDGED or RESOLVED.")
        try:
            page = alerts.alert_page(limit, offset, severity.lower() if severity else None, code,
                                  status.lower() if status else None, building)
        except DbUnavailable as exc:
            raise _db_unavailable(exc)
        if page is None:
            raise HTTPException(400, f"Unknown building_code: {building}.")
        total, rows = page
        return {"count": total, "limit": limit, "offset": offset, "items": [_alert(r) for r in rows]}

    @router.get("/alerts/{alert_id}", summary="One alert with its stored evidence", tags=page, response_model=AlertDetailResponse)
    def get_alert(alert_id: int):
        try:
            detail = alerts.alert_detail(alert_id)
        except DbUnavailable as exc:
            raise _db_unavailable(exc)
        if detail is None:
            raise HTTPException(404, "Alert not found")
        return {**_alert(detail), "evidence": detail["evidence"], "explanation": detail["explanation"],
                "explanation_source": detail["explanation_source"]}

    return router
