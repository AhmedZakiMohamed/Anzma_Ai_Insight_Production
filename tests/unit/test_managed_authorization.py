from __future__ import annotations

import unittest
from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi import HTTPException

from app.api import analytics_api
from app.domain.rbac import Authorization, Scope
from app.domain.authorization import RoleGrant, is_authorized, permitted_systems
from app.services.managed_identity import Principal
from app.api.managed_auth_api import _can_assign_grant
from app.api import chat_lite
from app.services.analytics.use_case import AnalyticsAuthorizationError, AnalyticsUseCase


def grant(role, buildings, systems, categories):
    return RoleGrant(role, frozenset(buildings), frozenset(systems), frozenset(categories))


class ManagedAuthorizationTests(unittest.TestCase):
    def test_access_requires_permission_and_each_explicit_scope(self):
        grants = (grant("operation_team", {"BLD-A"}, {"CCTV"}, {"operations"}),)
        self.assertTrue(is_authorized(grants, "operations.read", building_code="BLD-A",
                                      system_code="CCTV", data_category="operations"))
        self.assertFalse(is_authorized(grants, "operations.read", building_code="BLD-B",
                                       system_code="CCTV", data_category="operations"))
        self.assertFalse(is_authorized(grants, "operations.read", building_code="BLD-A",
                                       system_code="NETWORKING", data_category="operations"))
        self.assertFalse(is_authorized(grants, "operations.read", building_code="BLD-A",
                                       system_code="CCTV", data_category="security"))
        self.assertFalse(is_authorized(grants, "operations.read", building_code="BLD-A",
                                       system_code="CCTV", data_category="personnel"))

    def test_permitted_systems_are_intersected_with_user_grants(self):
        grants = (grant("operation_team", {"BLD-A"}, {"CCTV", "HVAC"}, {"operations"}),)
        self.assertEqual(permitted_systems(grants, "operations.read", building_code="BLD-A",
                                           data_category="operations", known_systems=["CCTV", "NETWORKING", "HVAC"]),
                         ("CCTV", "HVAC"))

    def test_admin_can_delegate_within_scope_but_not_expand_it(self):
        actor = (grant("administrator", {"BLD-A"}, {"CCTV"}, {"operations"}),)
        permitted = grant("maintenance_engineer", {"BLD-A"}, {"CCTV"}, {"operations"})
        expanded = grant("maintenance_engineer", {"BLD-B"}, {"CCTV"}, {"operations"})
        personnel = grant("maintenance_engineer", {"BLD-A"}, {"CCTV"}, {"personnel"})
        self.assertTrue(_can_assign_grant(actor, permitted))
        self.assertFalse(_can_assign_grant(actor, expanded))
        self.assertFalse(_can_assign_grant(actor, personnel))

    def test_analytics_route_delegates_managed_request_to_shared_use_case(self):
        use_case = SimpleNamespace(execute=Mock(return_value={"status": "PARTIAL"}))
        route = next(route for route in analytics_api.create_router(SimpleNamespace(connection=lambda: None), analytics_use_case=use_case).routes
                     if route.path == "/api/v1/analytics/execute")
        user = Principal("u-1", "operator@example.com", "Operator",
                         (grant("operation_team", {"BLD-A"}, {"CCTV"}, {"operations"}),))
        request = analytics_api.AnalyticsRequest(analysis="devices.offline_frequency",
            start_date=date(2026, 11, 1), end_date=date(2026, 11, 2), building_code="BLD-A")
        http_request = SimpleNamespace(state=SimpleNamespace(principal=user))
        self.assertEqual(route.endpoint(request, http_request), {"status": "PARTIAL"})
        use_case.execute.assert_called_once_with("devices.offline_frequency", date(2026, 11, 1), date(2026, 11, 2),
            building_code="BLD-A", after_local=request.after_local, systems=None, principal=user)

    def test_analytics_denies_out_of_scope_building_before_database_access(self):
        route = next(route for route in analytics_api.create_router(SimpleNamespace(connection=lambda: None)).routes
                     if route.path == "/api/v1/analytics/execute")
        user = Principal("u-1", "operator@example.com", "Operator",
                         (grant("operation_team", {"BLD-A"}, {"CCTV"}, {"operations"}),))
        request = analytics_api.AnalyticsRequest(analysis="devices.offline_frequency",
            start_date=date(2026, 11, 1), end_date=date(2026, 11, 2), building_code="BLD-B")
        http_request = SimpleNamespace(state=SimpleNamespace(principal=user))
        with self.assertRaises(HTTPException) as caught:
            route.endpoint(request, http_request)
        self.assertEqual(caught.exception.status_code, 403)

    def test_security_analysis_requires_security_grant(self):
        route = next(route for route in analytics_api.create_router(SimpleNamespace(connection=lambda: None)).routes
                     if route.path == "/api/v1/analytics/execute")
        user = Principal("u-1", "guard@example.com", "Guard",
                         (grant("security_guard", {"BLD-A"}, {"ACCESS_CONTROL"}, {"security"}),))
        request = analytics_api.AnalyticsRequest(analysis="doors.after_hours",
            start_date=date(2026, 11, 1), end_date=date(2026, 11, 2), building_code="BLD-A")
        http_request = SimpleNamespace(state=SimpleNamespace(principal=user))
        use_case = SimpleNamespace(execute=Mock(return_value={"status": "PARTIAL"}))
        route = next(route for route in analytics_api.create_router(SimpleNamespace(connection=lambda: None), analytics_use_case=use_case).routes
                     if route.path == "/api/v1/analytics/execute")
        result = route.endpoint(request, http_request)
        self.assertEqual(result["status"], "PARTIAL")
        use_case.execute.assert_called_once_with("doors.after_hours", date(2026, 11, 1), date(2026, 11, 2),
            building_code="BLD-A", after_local=request.after_local, systems=None, principal=user)

    def test_use_case_checks_managed_system_scope_before_database_access(self):
        user = Principal("u-1", "operator@example.com", "Operator",
                         (grant("operation_team", {"BLD-A"}, {"CCTV"}, {"operations"}),))
        use_case = AnalyticsUseCase(lambda: self.fail("database must not be opened for a denied scope"))
        with self.assertRaises(AnalyticsAuthorizationError) as caught:
            use_case.execute("devices.offline_frequency", date(2026, 11, 1), date(2026, 11, 2),
                              building_code="BLD-A", systems=["NETWORKING"], principal=user)
        self.assertEqual(caught.exception.code, "ANALYSIS_SCOPE_DENIED")

    def test_use_case_passes_only_authorized_systems_to_guarded_tool(self):
        user = Principal("u-1", "operator@example.com", "Operator",
                         (grant("operation_team", {"BLD-A"}, {"CCTV"}, {"operations"}),))

        class Cursor:
            def execute(self, query, params=None):
                self.query = query

            def fetchall(self):
                return [{"building_code": "BLD-A"}]

        cursor = Cursor()
        envelope = SimpleNamespace(to_dict=Mock(return_value={"status": "PARTIAL"}))
        expected = {"status": "PARTIAL"}
        use_case = AnalyticsUseCase(lambda: self.fail("injected cursor should be reused"))
        with patch("app.services.analytics.use_case.ensure_default_tools_registered"), \
                patch("app.services.analytics.use_case.run_tool", return_value=envelope) as run_tool, \
                patch("app.services.analytics.use_case.legacy_result_from_envelopes", return_value=expected):
            result = use_case.execute("devices.offline_frequency", date(2026, 11, 1), date(2026, 11, 2),
                                      building_code="BLD-A", principal=user, cursor=cursor)
        self.assertEqual(result, expected)
        args = run_tool.call_args.args
        self.assertEqual(args[0], "devices.offline_frequency")
        self.assertEqual(args[1]["systems"], ["CCTV"])
        self.assertEqual(args[2].subject, "u-1")
        self.assertEqual(args[2].authorized_buildings, frozenset({"BLD-A"}))

    def test_managed_chat_asks_for_building_before_running_analytics(self):
        authorization = Authorization(7, "operator@example.com", frozenset({"chat.use"}),
                                      (Scope(11, "CCTV"), Scope(12, "CCTV")))
        use_case = SimpleNamespace(execute=Mock())
        class Connection:
            def __enter__(self): return self
            def __exit__(self, *_): return False
            def cursor(self): return self
        router = chat_lite.create_router(SimpleNamespace(connection=Connection), use_llm_default=False,
                                         analytics_use_case=use_case)
        route = next(route for route in router.routes if route.path == "/chat" and "POST" in route.methods)
        request = SimpleNamespace(state=SimpleNamespace(authorization=authorization, rbac_systems=["CCTV"]))
        body = chat_lite.ChatIn(message="Which devices were offline from 2026-11-01 through 2026-11-02?")
        with patch("app.api.chat_lite.database_api.get_building_codes", return_value=["BLD-A", "BLD-B"]):
            result = route.endpoint(body, request)
        self.assertIn("choose one", result["answer"].lower())
        self.assertFalse(result["data_sufficient"])
        use_case.execute.assert_not_called()

    def test_managed_chat_typed_analytics_does_not_open_route_database(self):
        authorization = Authorization(7, "operator@example.com", frozenset({"chat.use"}),
                                      (Scope(11, "CCTV"),))

        def unexpected_connection():
            raise AssertionError("typed chat analytics must not open the route database")

        analytics_response = {"answer": "ok", "data_sufficient": True}
        use_case = SimpleNamespace(execute=Mock())
        router = chat_lite.create_router(SimpleNamespace(connection=unexpected_connection), use_llm_default=False,
                                         analytics_use_case=use_case)
        route = next(route for route in router.routes if route.path == "/chat" and "POST" in route.methods)
        request = SimpleNamespace(state=SimpleNamespace(authorization=authorization, rbac_systems=["CCTV"]))
        body = chat_lite.ChatIn(message="Which devices were offline from 2026-11-01 through 2026-11-02?")
        with patch("app.api.chat_lite.database_api.get_building_codes", return_value=["BLD-A"]), \
             patch("app.api.chat_lite._operational_query", return_value=analytics_response) as query:
            result = route.endpoint(body, request)
        self.assertEqual(result, analytics_response)
        query.assert_called_once()
        self.assertIsNone(query.call_args.args[0])
        self.assertIs(query.call_args.kwargs["analytics_use_case"], use_case)

    def test_managed_chat_blocks_non_analytics_operations(self):
        authorization = Authorization(7, "operator@example.com", frozenset({"chat.use"}),
                                      (Scope(11, "CCTV"),))
        use_case = SimpleNamespace(execute=Mock())
        class Connection:
            def __enter__(self): return self
            def __exit__(self, *_): return False
            def cursor(self): return self
        router = chat_lite.create_router(SimpleNamespace(connection=Connection), use_llm_default=False,
                                         analytics_use_case=use_case)
        route = next(route for route in router.routes if route.path == "/chat" and "POST" in route.methods)
        request = SimpleNamespace(state=SimpleNamespace(authorization=authorization, rbac_systems=["CCTV"]))
        body = chat_lite.ChatIn(message="Show current alerts")
        with patch("app.api.chat_lite.database_api.get_building_codes", return_value=["BLD-A"]), \
             self.assertRaises(HTTPException) as caught:
            route.endpoint(body, request)
        self.assertEqual(caught.exception.status_code, 403)
        use_case.execute.assert_not_called()


if __name__ == "__main__":
    unittest.main()
