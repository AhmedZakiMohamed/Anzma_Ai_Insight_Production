"""The Dashboards box implementation (private). The KPI reads still call the DB box database_api (the SQL is unchanged and
moves in step 20); the scope rules are the former ``AnalyticsUseCase._dashboard_scope``, and the equipment-health shaping the
former route body. Database and domain failures become the box typed errors here; no driver text leaves."""
from __future__ import annotations

import logging
import math
from contextlib import contextmanager
from time import perf_counter

from app.boxes.analytics.api import AnalyticsAuthorizationError, AnalyticsBuildingNotFound, AnalyticsDataUnavailable
from app.boxes.config.api import SYSTEM_CODES
from app.boxes.dashboards.api import SYSTEM_TO_UI
from app.boxes.dashboards.impl import estate
from app.boxes.dashboards.errors import (DashboardsAuthorizationError, DashboardsBuildingNotFound, DashboardsInvalid,
                                         DashboardsNoData, DashboardsUnavailable)
from app.boxes.db.api import OPERATIONAL_ERRORS, ConnectionProvider, DbUnavailable
from app.boxes.db import api as database_api

logger = logging.getLogger("anzma.dashboards")
_TABLES = ("buildings", "assets", "event_records", "telemetry_records", "incidents")
_RANK = {"CRITICAL": 0, "WARNING": 1, "UNKNOWN": 2, "OK": 3}


def _iso(moment):
    return moment.isoformat().replace("+00:00", "Z")


@contextmanager
def _typed():
    """The old route error mapping, as typed errors (NoDataError is checked before its parent DashboardError)."""
    try:
        yield
    except database_api.NoDataError as exc:
        raise DashboardsNoData(str(exc)) from exc
    except database_api.DashboardError as exc:
        raise DashboardsInvalid(str(exc)) from exc
    except (*OPERATIONAL_ERRORS, DbUnavailable) as exc:
        logger.warning("dashboard database error: %s", type(exc).__name__)   # driver text can carry credentials
        raise DashboardsUnavailable() from exc


def _dashboard_scope(identity, system_code, building_code, authorization, narrow=True):
    """Moved from ``AnalyticsUseCase._dashboard_scope``; only the error classes are the box ones. ``narrow=False`` (overview)
    keeps every permitted system so the tiles show them all; the DB box narrows the KPIs and bars by ``system_code``."""
    if authorization is None:
        return building_code, system_code, None
    if not authorization.scopes:
        raise DashboardsAuthorizationError("DASHBOARD_SCOPE_DENIED", "No dashboard data scope is assigned.")
    if any(scope.building_id is None and scope.system_type_code is None for scope in authorization.scopes):
        return building_code, system_code, None

    scopes = authorization.scopes
    building_ids = {scope.building_id for scope in scopes}
    if building_code is None and None not in building_ids and len(building_ids) == 1:
        codes = identity.building_codes(tuple(building_ids))
        if len(codes) == 1:
            building_code = codes[0]
    system_codes = {scope.system_type_code for scope in scopes}
    if system_code is None and None not in system_codes and len(system_codes) == 1:
        system_code = next(iter(system_codes))

    if building_code is not None:
        building_id = identity.building_id(building_code)
        if building_id is None:
            raise DashboardsBuildingNotFound(f"Unknown building_code: {building_code}.")
    else:
        building_id = None
    if not authorization.allows_scope(building_id, system_code):
        if building_code is None and None not in building_ids:
            raise DashboardsAuthorizationError(
                "DASHBOARD_BUILDING_REQUIRED", "Select a building within your assigned dashboard scope.")
        if system_code is None and None not in system_codes:
            raise DashboardsAuthorizationError(
                "DASHBOARD_SYSTEM_REQUIRED", "Select a system within your assigned dashboard scope.")
        raise DashboardsAuthorizationError("DASHBOARD_SCOPE_DENIED", "The requested dashboard scope is not allowed.")

    allowed_systems = tuple(code for code in SYSTEM_CODES if authorization.allows_scope(building_id, code))
    if system_code is not None and narrow:
        allowed_systems = tuple(code for code in allowed_systems if code == system_code)
    if not allowed_systems:
        raise DashboardsAuthorizationError("DASHBOARD_SCOPE_DENIED", "No dashboard systems are allowed here.")
    return building_code, system_code, allowed_systems


class DashboardsImpl:
    def __init__(self, db: ConnectionProvider, analytics, identity, discovery, contract_version: str):
        self.db = db
        self.analytics = analytics
        self.identity = identity
        self.discovery = discovery
        self._version = contract_version

    def filter_options(self, authorization=None) -> dict:
        with _typed():
            result, pairs = database_api.get_dashboard_filter_options()
            if authorization is not None:
                result = self.identity.restrict_filter_options(result, authorization, pairs)
            return result

    def summary(self, *, system_type=None, building_id=None, start_time=None, end_time=None, authorization=None) -> dict:
        # Defence in depth: the gateway already checks the scope; the box must not rely on it (G-5).
        if authorization is not None and not authorization.allows_scope(building_id, system_type):
            raise DashboardsAuthorizationError("DASHBOARD_SCOPE_DENIED", "The requested dashboard scope is not allowed.")
        with _typed():
            result = database_api.get_dashboard_summary(system_type=system_type, building_id=building_id,
                                                        start_time=start_time, end_time=end_time)
        if authorization is not None and not authorization.is_unrestricted:
            # The global data extent (and a default window taken from it) is not the caller's to see; the KPIs are unchanged.
            filters = result["filters"]
            filters["data_start"] = filters["data_end_exclusive"] = None
            if start_time is None:
                filters["start_time"] = None
            if end_time is None:
                filters["end_time_exclusive"] = None
        return result

    def overview(self, hours, *, system_code=None, building_code=None, authorization=None) -> dict:
        try:
            with _typed():
                building_code, system_code, allowed = _dashboard_scope(self.identity, system_code, building_code, authorization, narrow=False)
                return database_api.get_dashboard_overview(hours, system_code, building_code, allowed_systems=allowed)
        except DashboardsNoData:   # empty site: no telemetry and no events (contract 2.0.0)
            return {"window": None, "systems": [], "kpis": [], "incident_bars": []}

    def trends(self, hours, *, system_code=None, building_code=None, authorization=None) -> dict:
        try:
            with _typed():
                building_code, system_code, allowed = _dashboard_scope(self.identity, system_code, building_code, authorization)
                return database_api.get_dashboard_trends(hours, system_code, building_code, allowed_systems=allowed)
        except DashboardsNoData:   # empty site; bucket_minutes is the populated path's formula (db/impl/stored_reads.py)
            return {"window": None, "bucket_minutes": max(15, math.ceil(hours * 60 / 24 / 15) * 15), "buckets": [],
                    "events_by_system": {}, "hvac_avg_temp": [], "bandwidth_avg": [], "bandwidth_peak": [],
                    "bandwidth_unit": "%", "access_granted": None, "access_denied": None,
                    "top_assets": {"labels": [], "values": []}}

    def equipment_health(self, hours, *, system_code=None, building_code=None, authorization=None) -> dict:
        try:
            result = self.analytics.equipment_health(hours, system_code=system_code, building_code=building_code,
                                                     authorization=authorization)
        except AnalyticsAuthorizationError as exc:
            raise DashboardsAuthorizationError(exc.code, str(exc)) from exc
        except AnalyticsBuildingNotFound as exc:
            raise DashboardsBuildingNotFound(str(exc)) from exc
        except AnalyticsDataUnavailable:   # empty site (contract 2.0.0)
            return {"window": None, "items": []}
        except DbUnavailable as exc:
            logger.warning("dashboard database error: %s", type(exc).__name__)
            raise DashboardsUnavailable() from exc
        except ValueError as exc:
            raise DashboardsInvalid(str(exc)) from exc

        start, last, rows = result["start"], result["last"], result["items"]
        items = [{"asset_id": row["asset_id"], "name": row["name"],
                  "system_type": SYSTEM_TO_UI[row["system"]], "building": row["building"],
                  "floor": row["floor"], "zone": row["zone"], "status": row["status"],
                  "reason": row["reason"], "events": row["events"], "faults": row["faults"],
                  "warnings": row["warnings"], "criticals": row["criticals"],
                  "active_criticals": row["active_criticals"],
                  "last_seen": _iso(row["last_seen"]) if row["last_seen"] else None} for row in rows]
        items.sort(key=lambda item: (_RANK[item["status"]], item["system_type"], item["name"]))
        return {"window": {"from": _iso(start), "to": _iso(last), "hours": hours}, "items": items}

    def estate_overview(self, sources, *, all_buildings=False) -> dict:
        return estate.overview(self.discovery, sources, all_buildings)

    def estate_tree(self, sources, *, all_buildings=False) -> dict:
        return estate.tree(self.discovery, sources, all_buildings)

    def estate_nodes(self, source, kind=None, limit=200, offset=0, *, all_buildings=False) -> dict:
        return estate.nodes(self.discovery, source, kind, limit, offset, all_buildings)

    def health(self) -> dict:
        """Never raises; plain data; the message names the failure type only. Checks the tables the dashboard reads."""
        start = perf_counter()
        try:
            conn = self.db.connection(connect_timeout=2)
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT " + ", ".join(f"to_regclass('public.{t}') AS {t}" for t in _TABLES))
                    row = cur.fetchone()
                missing = [t for t in _TABLES if row[t] is None]
            finally:
                conn.close()
            check = {"name": "tables", "ok": not missing, "latency_ms": round((perf_counter() - start) * 1000, 1),
                     "message": "dashboard tables present" if not missing else "required tables missing"}
        except Exception as exc:
            logger.warning("dashboards health check failed: %s", type(exc).__name__)
            check = {"name": "tables", "ok": False, "latency_ms": None, "message": type(exc).__name__}
        return {"box": "dashboards", "status": "ok" if check["ok"] else "down", "contract_version": self._version,
                "checks": [check]}
