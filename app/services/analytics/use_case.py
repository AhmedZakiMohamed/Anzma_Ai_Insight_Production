"""Authorized Analytics feature entry point shared by HTTP and chat callers."""
from __future__ import annotations

from datetime import date, time
from typing import Any

from app.config.reference_data import SYSTEM_CODES
from app.domain.authorization import is_authorized, permitted_systems
from app.domain.tools.default_tools import ensure_default_tools_registered
from app.domain.tools.registry import DEFAULT_REGISTRY, ToolRegistry
from app.services.analytics.canonical import legacy_result_from_envelopes
from app.services.tool_runner import AuthContext, run_tool


class AnalyticsAuthorizationError(PermissionError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class AnalyticsUseCase:
    """Authorize, run guarded analytics tools, and preserve the existing response contract."""

    def __init__(self, connect, registry: ToolRegistry | None = None):
        self.connect = connect
        self.registry = DEFAULT_REGISTRY if registry is None else registry

    def execute(self, analysis: str, start_date: date, end_date: date, *,
                building_code: str | None = None, after_local: time = time(20, 0),
                systems: list[str] | tuple[str, ...] | None = None,
                principal=None, cursor=None) -> dict[str, Any]:
        if end_date < start_date:
            raise ValueError("end_date must be on or after start_date")
        if analysis not in {"doors.after_hours", "devices.offline_frequency"}:
            raise ValueError(f"unsupported analysis: {analysis}")

        authorized_systems = systems
        if principal is not None:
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
                                             after_local, authorized_systems, principal)
        with self.connect() as conn:
            with conn.cursor() as cur:
                return self._execute_with_cursor(cur, analysis, start_date, end_date, building_code,
                                                 after_local, authorized_systems, principal)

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
