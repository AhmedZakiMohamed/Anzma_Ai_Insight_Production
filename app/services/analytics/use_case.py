"""Authorized Analytics feature entry point shared by HTTP and chat callers."""
from __future__ import annotations

from datetime import date, time
from typing import Any

from app.config.reference_data import SYSTEM_CODES
from app.domain.authorization import is_authorized, permitted_systems
from app.domain.analytics.equipment_health import FAULT_EVENTS, FAULT_RECOVERY_PAIRS, NOT_COUNTED_EVENTS
from app.domain.tools.default_tools import ensure_default_tools_registered
from app.domain.tools.registry import DEFAULT_REGISTRY, ToolRegistry
from app.services.analytics.canonical import legacy_result_from_envelopes
from app.services import database_api
from app.services.tool_runner import AuthContext, run_tool
from app.domain.rbac import Authorization


class AnalyticsAuthorizationError(PermissionError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class AnalyticsBuildingNotFound(ValueError):
    """The requested building code is not registered."""


class AnalyticsDataUnavailable(RuntimeError):
    """The data needed for an analytics operation is unavailable."""


class AnalyticsUseCase:
    """Authorize, run guarded analytics tools, and preserve the existing response contract."""

    def __init__(self, connect, registry: ToolRegistry | None = None):
        self.connect = connect
        self.registry = DEFAULT_REGISTRY if registry is None else registry

    def dashboard_overview(self, hours: int, *, system_code: str | None = None,
                           building_code: str | None = None,
                           authorization: Authorization | None = None) -> dict[str, Any]:
        """Dashboard KPI view call point; PostgreSQL reads stay behind A_DB."""
        building_code, system_code, allowed_systems = self._dashboard_scope(
            system_code, building_code, authorization)
        return database_api.get_dashboard_overview(hours, system_code, building_code,
                                                  allowed_systems=allowed_systems)

    def dashboard_trends(self, hours: int, *, system_code: str | None = None,
                         building_code: str | None = None,
                         authorization: Authorization | None = None) -> dict[str, Any]:
        """Dashboard time-series call point; PostgreSQL reads stay behind A_DB."""
        building_code, system_code, allowed_systems = self._dashboard_scope(
            system_code, building_code, authorization)
        return database_api.get_dashboard_trends(hours, system_code, building_code,
                                                 allowed_systems=allowed_systems)

    @staticmethod
    def _dashboard_scope(system_code: str | None, building_code: str | None,
                         authorization: Authorization | None):
        if authorization is None:
            return building_code, system_code, None
        if not authorization.scopes:
            raise AnalyticsAuthorizationError("DASHBOARD_SCOPE_DENIED", "No dashboard data scope is assigned.")
        if any(scope.building_id is None and scope.system_type_code is None
               for scope in authorization.scopes):
            return building_code, system_code, None

        scopes = authorization.scopes
        building_ids = {scope.building_id for scope in scopes}
        if building_code is None and None not in building_ids and len(building_ids) == 1:
            codes = database_api.get_building_codes(tuple(building_ids))
            if len(codes) == 1:
                building_code = codes[0]
        system_codes = {scope.system_type_code for scope in scopes}
        if system_code is None and None not in system_codes and len(system_codes) == 1:
            system_code = next(iter(system_codes))

        if building_code is not None:
            building_id = database_api.get_building_id(building_code)
            if building_id is None:
                raise AnalyticsBuildingNotFound(f"Unknown building_code: {building_code}.")
        else:
            building_id = None
        if not authorization.allows_scope(building_id, system_code):
            if building_code is None and None not in building_ids:
                raise AnalyticsAuthorizationError(
                    "DASHBOARD_BUILDING_REQUIRED", "Select a building within your assigned dashboard scope.")
            if system_code is None and None not in system_codes:
                raise AnalyticsAuthorizationError(
                    "DASHBOARD_SYSTEM_REQUIRED", "Select a system within your assigned dashboard scope.")
            raise AnalyticsAuthorizationError("DASHBOARD_SCOPE_DENIED", "The requested dashboard scope is not allowed.")

        allowed_systems = tuple(code for code in SYSTEM_CODES
                                if authorization.allows_scope(building_id, code))
        if system_code is not None:
            allowed_systems = tuple(code for code in allowed_systems if code == system_code)
        if not allowed_systems:
            raise AnalyticsAuthorizationError("DASHBOARD_SCOPE_DENIED", "No dashboard systems are allowed here.")
        return building_code, system_code, allowed_systems

    def equipment_health(self, hours: int, *, system_code: str | None = None,
                         building_code: str | None = None, principal=None,
                         authorization=None) -> dict[str, Any]:
        """Return deterministic equipment-health results using the in-process A_DB API."""
        if not 1 <= hours <= 168:
            raise ValueError("hours must be between 1 and 168.")

        authz = authorization if authorization is not None else principal
        if authz is not None and hasattr(authz, "allows_scope"):
            if not building_code and not authz.has_all_buildings:
                raise AnalyticsAuthorizationError(
                    "BUILDING_SCOPE_REQUIRED", "Select one building within your assigned access.")
            building_id = database_api.get_building_id(building_code) if building_code else None
            if building_code and building_id is None:
                raise AnalyticsBuildingNotFound(f"Unknown building_code: {building_code}.")
            permitted = tuple(code for code in SYSTEM_CODES if authz.allows_scope(building_id, code))
            requested = (system_code,) if system_code is not None else permitted
            if not requested or any(code not in permitted for code in requested):
                raise AnalyticsAuthorizationError(
                    "ANALYSIS_SCOPE_DENIED",
                    "Your role does not allow equipment health for this building and system scope.")
            systems = tuple(requested)
        elif principal is not None:
            if not building_code:
                raise AnalyticsAuthorizationError(
                    "BUILDING_SCOPE_REQUIRED", "Select one building within your assigned access.")
            permitted = permitted_systems(principal.grants, "operations.read", building_code=building_code,
                                          data_category="operations", known_systems=SYSTEM_CODES)
            requested = (system_code,) if system_code is not None else permitted
            if not requested or any(code not in permitted for code in requested):
                raise AnalyticsAuthorizationError(
                    "ANALYSIS_SCOPE_DENIED",
                    "Your role does not allow equipment health for this building and system scope.")
            systems = tuple(requested)
        else:
            systems = (system_code,) if system_code is not None else tuple(SYSTEM_CODES)

        data = database_api.get_equipment_health_data(
            hours=hours, system_codes=systems, building_code=building_code,
            fault_recovery_pairs=FAULT_RECOVERY_PAIRS, not_counted_events=NOT_COUNTED_EVENTS,
            fault_events=FAULT_EVENTS,
        )
        if not data.building_found:
            raise AnalyticsBuildingNotFound(f"Unknown building_code: {building_code}.")
        if data.first_ts is None or data.last_ts is None:
            raise AnalyticsDataUnavailable("The database has no telemetry or events.")

        items = []
        for row in data.rows:
            if row["active_criticals"]:
                status, reason = "CRITICAL", f"{row['active_criticals']} active critical condition(s)"
            elif row["active_warning_alerts"]:
                status, reason = "WARNING", f"{row['active_warning_alerts']} active warning condition(s)"
            elif row["reports"] and row["telemetry"] == 0 and row["heartbeats"] == 0:
                status, reason = "WARNING", "No telemetry or heartbeat received in the window"
            elif row["warnings"]:
                status, reason = "WARNING", f"{row['warnings']} warning event(s) in the window"
            elif not row["reports"]:
                status, reason = "UNKNOWN", "No telemetry or events have ever been recorded"
            else:
                status, reason = "OK", "No warning or critical events"
            items.append({**row, "status": status, "reason": reason})
        return {"start": data.start, "last": data.last_ts, "items": items}

    def execute(self, analysis: str, start_date: date, end_date: date, *,
                building_code: str | None = None, after_local: time = time(20, 0),
                systems: list[str] | tuple[str, ...] | None = None,
                principal=None, authorization=None, cursor=None) -> dict[str, Any]:
        if end_date < start_date:
            raise ValueError("end_date must be on or after start_date")
        if analysis not in {"doors.after_hours", "devices.offline_frequency"}:
            raise ValueError(f"unsupported analysis: {analysis}")

        authz = authorization if authorization is not None else principal
        authorized_systems = systems
        if authz is not None and hasattr(authz, "allows_scope"):
            if not building_code and not authz.has_all_buildings:
                raise AnalyticsAuthorizationError(
                    "BUILDING_SCOPE_REQUIRED", "Select one building within your assigned access.")
            building_id = database_api.get_building_id(building_code) if building_code else None
            if building_code and building_id is None:
                raise AnalyticsBuildingNotFound(f"Unknown building_code: {building_code}.")
            if analysis == "doors.after_hours":
                requested = {code.strip().upper() for code in systems} if systems is not None else {"ACCESS_CONTROL"}
                if requested != {"ACCESS_CONTROL"} or not authz.allows_scope(building_id, "ACCESS_CONTROL"):
                    raise AnalyticsAuthorizationError(
                        "ANALYSIS_SCOPE_DENIED", "Your role does not allow this analysis for the selected building.")
            else:
                permitted = tuple(code for code in SYSTEM_CODES if authz.allows_scope(building_id, code))
                requested = tuple(dict.fromkeys(code.strip().upper() for code in systems)) \
                    if systems is not None else permitted
                if not requested or any(code not in permitted for code in requested):
                    raise AnalyticsAuthorizationError(
                        "ANALYSIS_SCOPE_DENIED",
                        "Your role does not allow this analysis for the selected building and systems.")
                authorized_systems = requested
        elif principal is not None:
            if not building_code:
                raise AnalyticsAuthorizationError(
                    "BUILDING_SCOPE_REQUIRED", "Select one building within your assigned access.")
            if analysis == "doors.after_hours":
                if systems is not None:
                    raise ValueError("systems does not apply to doors.after_hours")
                allowed = is_authorized(principal.grants, "security.events.read",
                                        building_code=building_code, system_code="ACCESS_CONTROL",
                                        data_category="security")
                if not allowed:
                    raise AnalyticsAuthorizationError(
                        "ANALYSIS_SCOPE_DENIED",
                        "Your role does not allow this analysis for the selected building.")
            else:
                permitted = permitted_systems(principal.grants, "operations.read",
                                              building_code=building_code, data_category="operations",
                                              known_systems=SYSTEM_CODES)
                requested = tuple(dict.fromkeys(code.strip().upper() for code in systems)) \
                    if systems is not None else permitted
                if not requested or any(code not in permitted for code in requested):
                    raise AnalyticsAuthorizationError(
                        "ANALYSIS_SCOPE_DENIED",
                        "Your role does not allow this analysis for the selected building and systems.")
                authorized_systems = requested

        # Managed users are authorized above before any database access. The
        # deployment-token mode intentionally retains its existing deployment-wide
        # building scope, materialized from registered buildings here.
        ensure_default_tools_registered(self.registry)
        if cursor is not None:
            return self._execute_with_cursor(cursor, analysis, start_date, end_date, building_code,
                                             after_local, authorized_systems, authz)
        with self.connect() as conn:
            with conn.cursor() as cur:
                return self._execute_with_cursor(cur, analysis, start_date, end_date, building_code,
                                                 after_local, authorized_systems, authz)

    def _execute_with_cursor(self, cur, analysis, start_date, end_date, building_code,
                             after_local, systems, principal):
        if building_code:
            cur.execute("SELECT building_code FROM buildings WHERE building_code = %s ORDER BY building_code",
                        (building_code,))
        else:
            cur.execute("SELECT building_code FROM buildings ORDER BY building_code")
        building_codes = [row["building_code"] for row in cur.fetchall()]
        if building_code and not building_codes:
            raise ValueError("building_code is not registered")
        if not building_codes:
            raise ValueError("no buildings are registered")

        auth_context = AuthContext(
            subject=str(principal.user_id) if principal is not None else "deployment-token",
            authorized_buildings=frozenset(building_codes),
        )
        envelopes = []
        for code in building_codes:
            args = {"building": code, "start": start_date.isoformat(), "end": end_date.isoformat()}
            if analysis == "doors.after_hours":
                args["after_local"] = after_local.isoformat(timespec="minutes")
            elif systems is not None:
                args["systems"] = list(systems)
            envelopes.append(run_tool(analysis, args, auth_context, registry=self.registry).to_dict())

        parameters = {"start_date": start_date.isoformat(), "end_date": end_date.isoformat(),
                      "building_code": building_code}
        if analysis == "doors.after_hours":
            parameters["after_local"] = after_local.isoformat(timespec="minutes")
        elif systems is not None:
            parameters["systems"] = list(systems)
        return legacy_result_from_envelopes(analysis, envelopes, parameters, cur)
