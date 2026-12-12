"""R3-3 (step 12): the 016 grants checks (authorization.is_authorized / permitted_systems on principal.grants) are removed.

Each test below proves the Identity scope (rbac.Authorization) still refuses what the removed check refused, before any
database access: a building or system the user has no grant for, a user with no grant at all, a caller without a scope.
"""
from __future__ import annotations

import unittest
from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi import HTTPException

from app.api import analytics_api
from app.boxes.identity.impl.rbac import Authorization, Scope
from app.api import chat_lite
from app.boxes.chat.api import chat_box
from app.boxes.analytics.impl.use_case import AnalyticsAuthorizationError, AnalyticsBuildingNotFound, AnalyticsUseCase

GET_ID = "app.boxes.analytics.impl.use_case.database_api.get_building_id"
BUILDING_IDS = {"BLD-A": 11, "BLD-B": 12}


def _authz(*scopes):
    return Authorization(7, "operator@example.com", frozenset({"analytics.run"}), tuple(scopes))


def _identity(codes):
    return SimpleNamespace(building_codes=lambda ids: codes)


def _no_db():
    def connect():
        raise AssertionError("database must not be opened for a denied scope")
    return AnalyticsUseCase(connect)


class IdentityScopeCoversRemovedChecks(unittest.TestCase):
    def _denied(self, analysis, authz, **kw):
        with patch(GET_ID, side_effect=BUILDING_IDS.get), \
                patch("app.boxes.analytics.impl.use_case.database_api.get_equipment_health_data") as health:
            with self.assertRaises(AnalyticsAuthorizationError) as caught:
                if analysis == "equipment_health":
                    _no_db().equipment_health(24, authorization=authz, **kw)
                else:
                    _no_db().execute(analysis, date(2026, 11, 1), date(2026, 11, 2), authorization=authz, **kw)
            health.assert_not_called()
        return caught.exception.code

    def test_building_without_a_grant_is_refused(self):
        authz = _authz(Scope(11, "CCTV"))
        for analysis in ("devices.offline_frequency", "doors.after_hours", "equipment_health"):
            self.assertEqual(self._denied(analysis, authz, building_code="BLD-B"), "ANALYSIS_SCOPE_DENIED", analysis)

    def test_system_without_a_grant_is_refused(self):
        authz = _authz(Scope(11, "CCTV"))
        self.assertEqual(self._denied("devices.offline_frequency", authz, building_code="BLD-A", systems=["NETWORKING"]),
                         "ANALYSIS_SCOPE_DENIED")
        self.assertEqual(self._denied("equipment_health", authz, building_code="BLD-A", system_code="HVAC"),
                         "ANALYSIS_SCOPE_DENIED")

    def test_security_analysis_needs_the_access_control_scope(self):
        self.assertEqual(self._denied("doors.after_hours", _authz(Scope(11, "CCTV")), building_code="BLD-A"),
                         "ANALYSIS_SCOPE_DENIED")

    def test_user_with_no_grant_at_all_is_refused(self):
        for analysis in ("devices.offline_frequency", "doors.after_hours", "equipment_health"):
            self.assertEqual(self._denied(analysis, _authz(), building_code="BLD-A"), "ANALYSIS_SCOPE_DENIED", analysis)

    def test_restricted_user_must_name_a_building(self):
        authz = _authz(Scope(11, "CCTV"))
        for analysis in ("devices.offline_frequency", "equipment_health"):
            self.assertEqual(self._denied(analysis, authz), "BUILDING_SCOPE_REQUIRED", analysis)

    def test_caller_that_cannot_state_a_scope_is_refused_not_unrestricted(self):
        legacy = SimpleNamespace(grants=())   # the removed 016 Principal shape
        for analysis in ("devices.offline_frequency", "doors.after_hours", "equipment_health"):
            self.assertEqual(self._denied(analysis, legacy, building_code="BLD-A"), "ANALYSIS_SCOPE_DENIED", analysis)

    def test_unknown_building_is_not_found_for_a_scoped_user(self):
        with patch(GET_ID, return_value=None), self.assertRaises(AnalyticsBuildingNotFound):
            _no_db().execute("devices.offline_frequency", date(2026, 11, 1), date(2026, 11, 2),
                             authorization=_authz(Scope(None, "CCTV")), building_code="NOPE")

    def test_the_principal_keyword_is_gone(self):
        with self.assertRaises(TypeError):
            _no_db().execute("devices.offline_frequency", date(2026, 11, 1), date(2026, 11, 2), principal=object())
        with self.assertRaises(TypeError):
            _no_db().equipment_health(24, principal=object())

    def test_route_passes_the_identity_authorization_and_systems_to_the_use_case(self):
        use_case = SimpleNamespace(execute=Mock(return_value={"status": "PARTIAL"}))
        route = next(r for r in analytics_api.create_router(use_case).routes if r.path == "/api/v1/analytics/execute")
        authz = _authz(Scope(11, "CCTV"))
        request = analytics_api.AnalyticsRequest(analysis="devices.offline_frequency",
            start_date=date(2026, 11, 1), end_date=date(2026, 11, 2), building_code="BLD-A")
        http_request = SimpleNamespace(state=SimpleNamespace(authorization=authz, rbac_systems=["CCTV"]))
        self.assertEqual(route.endpoint(request, http_request), {"status": "PARTIAL"})
        use_case.execute.assert_called_once_with("devices.offline_frequency", date(2026, 11, 1), date(2026, 11, 2),
            building_code="BLD-A", after_local=request.after_local, systems=["CCTV"], authorization=authz)

    def test_route_refuses_a_signed_in_caller_without_an_authorization(self):
        use_case = SimpleNamespace(execute=Mock())
        route = next(r for r in analytics_api.create_router(use_case).routes if r.path == "/api/v1/analytics/execute")
        request = analytics_api.AnalyticsRequest(analysis="doors.after_hours",
            start_date=date(2026, 11, 1), end_date=date(2026, 11, 2), building_code="BLD-A")
        http_request = SimpleNamespace(state=SimpleNamespace(principal=SimpleNamespace(kind="service")))
        with self.assertRaises(HTTPException) as caught:
            route.endpoint(request, http_request)
        self.assertEqual(caught.exception.status_code, 403)
        use_case.execute.assert_not_called()

    def test_use_case_passes_only_authorized_systems_to_guarded_tool(self):
        class Cursor:
            def execute(self, query, params=None):
                self.query = query

            def fetchall(self):
                return [{"building_id": 11, "building_code": "BLD-A"}]

        envelope = SimpleNamespace(to_dict=Mock(return_value={"status": "PARTIAL"}))
        expected = {"status": "PARTIAL"}
        use_case = AnalyticsUseCase(lambda: self.fail("injected cursor should be reused"))
        with patch(GET_ID, side_effect=BUILDING_IDS.get), \
                patch("app.boxes.analytics.impl.use_case.ensure_default_tools_registered"), \
                patch("app.boxes.analytics.impl.use_case.run_tool", return_value=envelope) as run_tool, \
                patch("app.boxes.analytics.impl.use_case.legacy_result_from_envelopes", return_value=expected):
            result = use_case.execute("devices.offline_frequency", date(2026, 11, 1), date(2026, 11, 2),
                                      building_code="BLD-A", authorization=_authz(Scope(11, "CCTV")), cursor=Cursor())
        self.assertEqual(result, expected)
        args = run_tool.call_args.args
        self.assertEqual(args[0], "devices.offline_frequency")
        self.assertEqual(args[1]["systems"], ["CCTV"])
        self.assertEqual(args[2].subject, "7")
        self.assertEqual(args[2].authorized_buildings, frozenset({"BLD-A"}))


class ConnectorManagementFailsClosedBeforeLookup(unittest.TestCase):
    """O3 router (unwired): a signed-in caller gets the same 403 for a known and an unknown source, with no lookup first."""

    def test_same_403_and_no_source_lookup_for_every_source_route(self):
        from fastapi import FastAPI, Request
        from fastapi.testclient import TestClient
        from app.api import connector_management_api as cma

        app = FastAPI()

        @app.middleware("http")
        async def signed_in(request: Request, call_next):
            request.state.principal = SimpleNamespace(kind="user", user_id=7)
            return await call_next(request)

        app.include_router(cma.create_router(lambda: None))
        window = {"from_utc": "2026-11-01T00:00:00Z", "to_utc": "2026-11-02T00:00:00Z"}
        maps = {"mappings": [{"external_asset_id": "a", "asset_code": "b"}]}
        calls = [("post", "/discover?from_utc=2026-11-01T00:00:00Z&to_utc=2026-11-02T00:00:00Z", None), ("get", "/mapping-options", None), ("put", "/mappings", maps),
                 ("post", "/sync", window), ("get", "/sync-status", None)]
        with patch.object(cma, "_source_context", side_effect=AssertionError("looked up before authorizing")):
            client = TestClient(app)
            for method, suffix, body in calls:
                seen = {getattr(client, method)(f"/api/v1/connectors/sources/{code}{suffix}",
                                                **({"json": body} if body is not None else {})).status_code
                        for code in ("known-source", "no-such-source")}
                self.assertEqual(seen, {403}, suffix)


class ManagedChatTests(unittest.TestCase):

    def test_managed_chat_asks_for_building_before_running_analytics(self):
        authorization = Authorization(7, "operator@example.com", frozenset({"chat.use"}),
                                      (Scope(11, "CCTV"), Scope(12, "CCTV")))
        use_case = SimpleNamespace(execute=Mock())
        router = chat_lite.create_router(chat_box(None, use_case, identity=_identity(["BLD-A", "BLD-B"]), use_llm_default=False))
        route = next(route for route in router.routes if route.path == "/chat" and "POST" in route.methods)
        request = SimpleNamespace(state=SimpleNamespace(authorization=authorization, rbac_systems=["CCTV"]))
        body = chat_lite.ChatIn(message="Which devices were offline from 2026-11-01 through 2026-11-02?")
        result = route.endpoint(body, request)
        self.assertIn("choose one", result["answer"].lower())
        self.assertFalse(result["data_sufficient"])
        use_case.execute.assert_not_called()

    def test_managed_chat_typed_analytics_does_not_open_route_database(self):
        authorization = Authorization(7, "operator@example.com", frozenset({"chat.use"}),
                                      (Scope(11, "CCTV"),))

        analytics_response = {"answer": "ok", "data_sufficient": True}
        use_case = SimpleNamespace(execute=Mock())
        router = chat_lite.create_router(chat_box(None, use_case, identity=_identity(["BLD-A"]), use_llm_default=False))
        route = next(route for route in router.routes if route.path == "/chat" and "POST" in route.methods)
        request = SimpleNamespace(state=SimpleNamespace(authorization=authorization, rbac_systems=["CCTV"]))
        body = chat_lite.ChatIn(message="Which devices were offline from 2026-11-01 through 2026-11-02?")
        with patch("app.boxes.chat.impl.answers._operational_query", return_value=analytics_response) as query:
            result = route.endpoint(body, request)
        self.assertEqual(result, analytics_response)
        query.assert_called_once()
        self.assertEqual(query.call_args.args[:2], (body.message, "en"))   # no cursor argument any more (step 16, G-70)
        self.assertIs(query.call_args.kwargs["analytics"], use_case)

    def test_managed_chat_blocks_non_analytics_operations(self):
        authorization = Authorization(7, "operator@example.com", frozenset({"chat.use"}),
                                      (Scope(11, "CCTV"),))
        use_case = SimpleNamespace(execute=Mock())
        router = chat_lite.create_router(chat_box(None, use_case, identity=_identity(["BLD-A"]), use_llm_default=False))
        route = next(route for route in router.routes if route.path == "/chat" and "POST" in route.methods)
        request = SimpleNamespace(state=SimpleNamespace(authorization=authorization, rbac_systems=["CCTV"]))
        body = chat_lite.ChatIn(message="Show current alerts")
        with self.assertRaises(HTTPException) as caught:
            route.endpoint(body, request)
        self.assertEqual(caught.exception.status_code, 403)
        use_case.execute.assert_not_called()


if __name__ == "__main__":
    unittest.main()
