"""Role/route matrix and scope-isolation regression tests for Task RBAC."""
import unittest
from types import SimpleNamespace
from unittest import mock

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app.boxes.identity.impl import rbac
from app.boxes.identity.impl import security as identity_security


ROLE_PERMISSIONS = {
    "Administrator": {"*"},
    "Operation": {"dashboard.view", "dashboard.customize", "incidents.view", "incidents.ack",
                  "incidents.resolve", "alerts.view", "alerts.explain", "alerts.run_detection",
                  "equipment.view", "chat.use", "analytics.run"},
    "Security": {"dashboard.view", "dashboard.customize", "incidents.view", "incidents.ack",
                 "alerts.view", "alerts.explain", "equipment.view", "chat.use", "analytics.run"},
    "Maintenance": {"dashboard.view", "dashboard.customize", "incidents.view", "incidents.ack",
                    "incidents.resolve", "alerts.view", "alerts.explain", "equipment.view", "chat.use",
                    "analytics.run"},
    "Technical": {"dashboard.view", "dashboard.customize", "incidents.view", "alerts.view",
                   "alerts.explain", "equipment.view", "chat.use", "analytics.run", "sources.view",
                   "connectors.test"},
    "Executive": {"dashboard.view", "dashboard.customize", "analytics.run"},
}


class RoutePermissionMatrixTests(unittest.TestCase):
    def test_seeded_role_allow_deny_matrix_covers_each_policy(self):
        routes = [("GET", path) for path in (
            "/auth/me", "/setup", "/dashboard/filters", "/dashboard/summary", "/dashboard/overview",
            "/dashboard/trends", "/dashboard/equipment-health", "/alerts", "/alerts/8", "/incidents",
            "/incidents/8", "/incidents/8/evidence", "/chat/questions", "/api/v1/alerts/stream",
            "/api/v1/alerts/stream/latest", "/api/v1/freshness", "/api/v1/sources/liveness",
            "/api/v1/data-gaps")] + [("POST", path) for path in (
            "/alerts", "/alerts/8/explain", "/alerts/run", "/incidents/8/status", "/chat",
            "/api/v1/analytics/execute", "/api/v1/connectors/test-connection", "/events",
            "/auth/forgot-password",
            "/admin/users/invitations", "/admin/users/8/invitation/resend",
            "/admin/users/8/password-reset", "/admin/roles",
            "/admin/users/8/disable", "/admin/users/8/enable",
            "/auth/accept-invite", "/auth/reset-password")]
        routes += [("GET", path) for path in ("/admin/permissions", "/admin/roles", "/admin/users",
                                                "/admin/users/8", "/admin/audit", "/admin/scope-options",
                                                "/admin/users/8/access")]
        routes += [("PUT", "/admin/users/8/access")]
        routes += [("PATCH", path) for path in ("/admin/roles/8", "/admin/users/8")]
        routes += [("DELETE", path) for path in ("/admin/roles/8", "/admin/users/8")]
        for method, path in routes:
            required = rbac.route_permission(method, path)
            self.assertIsNot(required, rbac.UNMAPPED, f"missing policy: {method} {path}")
            if required is None:
                continue
            for role, permissions in ROLE_PERMISSIONS.items():
                with self.subTest(path=path, role=role):
                    required_set = set(required) if isinstance(required, tuple) else {required}
                    authz = rbac.Authorization(1, "matrix@example.test", frozenset(permissions),
                                               (rbac.Scope(None, None),))
                    denied = rbac.permission_denial(authz, method, path)
                    self.assertEqual(denied is None, "*" in permissions or bool(required_set & permissions))

    def test_ack_and_resolve_are_authorized_separately(self):
        security = rbac.Authorization(2, "security@example.test", frozenset({"incidents.ack"}),
                                      (rbac.Scope(None, None),))
        self.assertIsNone(rbac.permission_denial(security, "POST", "/incidents/1/status", "incidents.ack"))
        self.assertIsNotNone(rbac.permission_denial(security, "POST", "/incidents/1/status", "incidents.resolve"))

    def test_every_registered_operational_route_has_a_policy(self):
        from app.main import api
        skipped = {"/", "/dashboard", "/health", "/ready", "/auth/session", "/auth/login",
                   "/auth/logout", "/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"}
        for route in api.routes:
            path = getattr(route, "path", "")
            if path in skipped or path.startswith("/static/") or path.startswith("/api/v1/ingest/"):
                continue
            concrete = (path.replace("{incident_id}", "1").replace("{alert_id}", "1")
                        .replace("{user_id}", "1").replace("{role_id}", "1").replace("{source}", "SRC")
                        .replace("{dashboard_id}", "1")
                        .replace("{team_id}", "1").replace("{ticket_id}", "1").replace("{asset_id}", "1")
                        .replace("{proposal_id}", "1")
                        .replace("{connection_id}", "00000000-0000-4000-8000-000000000001"))
            for method in getattr(route, "methods", set()) or set():
                if method in {"HEAD", "OPTIONS"}:
                    continue
                self.assertIsNot(rbac.route_permission(method, concrete), rbac.UNMAPPED,
                                 f"unmapped API route: {method} {path}")


class ScopeIsolationTests(unittest.TestCase):
    def setUp(self):
        self.security = rbac.Authorization(7, "security@example.test", frozenset({"chat.use", "alerts.view", "analytics.run"}),
                                          (rbac.Scope(None, "ACCESS_CONTROL"), rbac.Scope(None, "CCTV")))
        self.maintenance = rbac.Authorization(8, "maint@example.test", frozenset({"chat.use"}),
                                             (rbac.Scope(None, "HVAC"),))

    def test_system_scope_is_exact_and_building_scope_is_checked_as_a_pair(self):
        self.assertTrue(self.security.allows_scope(3, "CCTV"))
        self.assertFalse(self.security.allows_scope(3, "HVAC"))
        scoped = rbac.Authorization(9, "scoped@example.test", frozenset({"dashboard.view"}),
                                    (rbac.Scope(3, "HVAC"),))
        self.assertTrue(scoped.allows_scope(3, "HVAC"))
        self.assertFalse(scoped.allows_scope(4, "HVAC"))
        self.assertFalse(scoped.allows_scope(3, "CCTV"))

    def test_dashboard_filter_options_hide_unassigned_pairs_and_global_counts(self):
        scoped = rbac.Authorization(12, "scoped@example.test", frozenset({"dashboard.view"}),
                                    (rbac.Scope(3, "HVAC"), rbac.Scope(None, "CCTV")))
        result = {"buildings": [{"building_id": 3}, {"building_id": 4}],
                  "systems": [{"code": "HVAC", "assets": 8}, {"code": "CCTV", "assets": 2},
                              {"code": "FIRE_ALARM", "assets": 1}],
                  "data_start": "secret", "data_end_exclusive": "secret"}
        pairs = [{"building_id": 3, "system_code": "HVAC"}, {"building_id": 4, "system_code": "HVAC"},
                 {"building_id": 3, "system_code": "CCTV"}, {"building_id": 4, "system_code": "CCTV"},
                 {"building_id": 4, "system_code": "FIRE_ALARM"}]
        filtered = rbac.restrict_filter_options(result, scoped, pairs)
        self.assertEqual(filtered["buildings"], [{"building_id": 3}, {"building_id": 4}])
        self.assertEqual(filtered["systems"], [{"code": "HVAC", "assets": None},
                                               {"code": "CCTV", "assets": None}])
        self.assertIsNone(filtered["data_start"])
        self.assertIsNone(filtered["data_end_exclusive"])

    def test_chat_route_runs_only_canonical_scoped_analytics_for_limited_role(self):
        from app.api import chat_lite
        from app.boxes.chat.api import chat_box

        authz = self.security

        app = FastAPI()

        @app.middleware("http")
        async def attach_user_scope(request: Request, call_next):
            request.state.authorization = authz
            request.state.rbac_systems = ["CCTV"]
            return await call_next(request)

        execute = mock.Mock()
        app.include_router(chat_lite.create_router(chat_box(None, SimpleNamespace(execute=execute), identity=None, use_llm_default=False)))
        client = TestClient(app)
        good = {"message": "Most offline devices from 2026-01-01 to 2026-01-02", "building_code": "BLDG-A"}
        result = {"status": "COMPLETE", "rows": [], "total_rows": 0, "limitations": [],
                  "data_as_of": "2026-01-02T00:00:00Z", "limitation_codes": [], "limitation_details": []}
        execute.return_value = result
        response = client.post("/chat", json=good)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(execute.call_args.kwargs["building_code"], "BLDG-A")
        self.assertEqual(execute.call_args.kwargs["systems"], ["CCTV"])

    def test_chat_scope_cannot_cross_buildings(self):
        scoped = rbac.Authorization(11, "scoped@example.test", frozenset({"chat.use"}),
                                    (rbac.Scope(3, "CCTV"),))
        error = rbac.chat_scope_error(scoped, {"message": "offline devices", "building_code": "OTHER"},
                                      building_id=4)
        self.assertIn("outside", error)

    def test_empty_role_scope_denies_all(self):
        no_scope = rbac.Authorization(10, "empty@example.test", frozenset({"dashboard.view"}), ())
        self.assertFalse(no_scope.allows_scope(3, "HVAC"))
        self.assertIn("building", rbac.scope_filter_error(no_scope, "/dashboard/overview", {}))

    def test_collection_reads_require_scope_selectors_and_reject_out_of_scope_chat(self):
        self.assertIn("system", rbac.scope_filter_error(self.security, "/alerts", {}))
        self.assertIsNone(rbac.scope_filter_error(self.security, "/alerts", {"system_type": "CCTV"}))
        self.assertIn("system", rbac.scope_filter_error(self.security, "/alerts", {"system": "HVAC"}))
        self.assertIn("outside", rbac.scope_filter_error(self.security, "/alerts", {"system_type": "HVAC"}))
        for path in ("/api/v1/freshness", "/api/v1/data-gaps"):
            self.assertIsNone(rbac.scope_filter_error(self.security, path, {"system_type": "CCTV"}))
            self.assertIn("system", rbac.scope_filter_error(self.security, path, {}))
        self.assertIsNotNone(rbac.scope_filter_error(self.security, "/api/v1/sources/liveness",
                                                     {"system_type": "CCTV"}))
        self.assertIsNone(rbac.chat_scope_error(self.security, {"message": "How many offline devices?"}))
        self.assertIn("safely scoped", rbac.chat_scope_error(self.security, {"message": "What is the HVAC status?"}))

    def test_only_selectors_consumed_by_each_handler_can_satisfy_building_scope(self):
        scoped = rbac.Authorization(23, "building@example.test", frozenset({"alerts.view", "dashboard.view"}),
                                    (rbac.Scope(3, None),))
        for ignored in ({"building_code": "BLDG-A"}, {"building_id": "3"}):
            with self.subTest(selector=ignored):
                self.assertIn("building", rbac.scope_filter_error(scoped, "/alerts", ignored))
                self.assertIn("building", rbac.scope_filter_error(scoped, "/incidents", ignored))
        self.assertIsNone(rbac.scope_filter_error(scoped, "/alerts", {"building": "BLDG-A"}))
        self.assertIsNone(rbac.scope_filter_error(scoped, "/dashboard/summary", {"building_id": "3"}))
        self.assertIsNone(rbac.scope_filter_error(scoped, "/api/v1/freshness", {"building_code": "BLDG-A"}))

    def test_ignored_system_alias_does_not_satisfy_a_restricted_collection_filter(self):
        scoped = rbac.Authorization(27, "cctv@example.test", frozenset({"alerts.view"}),
                                    (rbac.Scope(None, "CCTV"),))
        self.assertIn("system", rbac.scope_filter_error(scoped, "/alerts", {"system": "CCTV"}))
        self.assertIsNone(rbac.scope_filter_error(scoped, "/alerts", {"system_type": "CCTV"}))

    def test_source_liveness_is_refused_to_system_restricted_users(self):
        """Liveness is per data source, which can span systems; it cannot be filtered by system."""
        scoped = rbac.Authorization(28, "cctv@example.test", frozenset({"sources.view"}),
                                    (rbac.Scope(None, "CCTV"),))
        self.assertIsNotNone(rbac.scope_filter_error(scoped, "/api/v1/sources/liveness", {"system_type": "CCTV"}))
        for path in ("/api/v1/freshness", "/api/v1/data-gaps"):
            self.assertIsNone(rbac.scope_filter_error(scoped, path, {"system_type": "CCTV"}))

    def test_incident_location_building_scope_is_checked_independently(self):
        scoped = rbac.Authorization(24, "cctv@example.test", frozenset({"incidents.view"}),
                                    (rbac.Scope(None, "CCTV"),))
        self.assertTrue(scoped.allows_building(3))
        self.assertFalse(scoped.allows_building(None))
        building_scoped = rbac.Authorization(25, "building@example.test", frozenset({"incidents.view"}),
                                             (rbac.Scope(3, None),))
        self.assertTrue(building_scoped.allows_building(3))
        self.assertFalse(building_scoped.allows_building(4))

    def test_scoped_audit_listing_fails_closed_without_a_scope_filter(self):
        scoped = rbac.Authorization(26, "auditor@example.test", frozenset({"audit.view"}),
                                    (rbac.Scope(3, "CCTV"),))
        self.assertIn("does not support", rbac.scope_filter_error(scoped, "/admin/audit", {}))


class RoleCombinationTests(unittest.TestCase):
    """A permission applies only within the scopes of the roles that grant it (review finding H3)."""

    ROWS = [
        # Security role: alerts.view, limited to CCTV and access control.
        {"permission_code": "alerts.view", "scope_id": 1, "building_id": None, "system_type_code": "CCTV",
         "email": "mixed@example.test", "role_name": "Security"},
        {"permission_code": "alerts.view", "scope_id": 2, "building_id": None, "system_type_code": "ACCESS_CONTROL",
         "email": "mixed@example.test", "role_name": "Security"},
        # Executive role: every building and system, but only the dashboard.
        {"permission_code": "dashboard.view", "scope_id": 3, "building_id": None, "system_type_code": None,
         "email": "mixed@example.test", "role_name": "Executive"},
    ]

    def _authorization(self):
        rows = self.ROWS

        class Cursor:
            def execute(self, *_):
                pass

            def fetchall(self):
                return rows

        return rbac.load_authorization(Cursor(), 31)

    def test_each_permission_is_limited_to_its_own_roles_scopes(self):
        authz = self._authorization()
        alerts = authz.for_permissions(["alerts.view"])
        self.assertTrue(alerts.allows_scope(5, "CCTV"))
        self.assertFalse(alerts.allows_scope(5, "HVAC"))
        self.assertFalse(alerts.has_all_systems)
        dashboard = authz.for_permissions(["dashboard.view"])
        self.assertTrue(dashboard.allows_scope(5, "HVAC"))
        # Narrowing is reversible: it keeps the per-permission map, not just the narrowed scopes.
        self.assertTrue(alerts.for_permissions(["dashboard.view"]).allows_scope(5, "HVAC"))
        self.assertFalse(authz.for_permissions(["users.manage"]).scopes)

    def test_hand_built_authorization_keeps_legacy_behaviour(self):
        legacy = rbac.Authorization(1, "x@example.test", frozenset({"alerts.view"}), (rbac.Scope(None, None),))
        self.assertIs(legacy.for_permissions(["alerts.view"]), legacy)


class HttpRbacMiddlewareTests(unittest.TestCase):
    def setUp(self):
        self.security = rbac.Authorization(7, "security@example.test", frozenset({"chat.use", "alerts.view"}),
                                           (rbac.Scope(None, "ACCESS_CONTROL"), rbac.Scope(None, "CCTV")))

    def test_authenticated_http_route_applies_role_permission_and_audits_decision(self):
        from app import main
        from app.boxes.identity.impl.auth_service import Principal

        class Cursor:
            def __init__(self, permission):
                self.permission = permission
                self.rows = []
                self.audit = []

            def execute(self, query, params=None):
                if "SELECT DISTINCT p.permission_code" in query:
                    self.rows = [{"permission_code": self.permission, "scope_id": 1, "building_id": None,
                                  "system_type_code": None, "email": "operator@example.test"}]
                elif "INSERT INTO audit_log" in query:
                    self.audit.append((query, params))

            def fetchall(self):
                return self.rows

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

            def fetchone(self):
                return self.rows[0] if self.rows else None

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

        class Connection:
            def __init__(self, permission):
                self.cur = Cursor(permission)
                self.commits = 0

            def cursor(self):
                return self.cur

            def commit(self):
                self.commits += 1

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

        class Auth:
            def resolve(self, _token):
                return Principal("user", 1, "operator@example.test", "Operator", 5)

        for permission, expected in (("chat.use", 200), ("analytics.run", 403)):
            with self.subTest(permission=permission):
                conn = Connection(permission)
                with mock.patch.object(main.container.identity, "auth_disabled", False), \
                     mock.patch.object(identity_security, "authenticator", Auth()), \
                     mock.patch("app.boxes.db.impl.connection.connect", return_value=conn):
                    response = TestClient(main.api).get("/chat/questions", headers={"Authorization": "Bearer token"})
                self.assertEqual(response.status_code, expected)
                self.assertEqual(conn.commits, 1)
                self.assertEqual(len(conn.cur.audit), 1)
                self.assertIn("api.access_granted" if expected == 200 else "api.access_denied",
                              str(conn.cur.audit[0][1]))

    def test_collection_request_outside_system_scope_is_denied_and_audited(self):
        from app import main
        from app.boxes.identity.impl.auth_service import Principal

        class Cursor:
            def __init__(self):
                self.rows = []
                self.audit = []

            def execute(self, query, params=None):
                if "SELECT DISTINCT p.permission_code" in query:
                    self.rows = [{"permission_code": "alerts.view", "scope_id": 1, "building_id": None,
                                  "system_type_code": "CCTV", "email": "operator@example.test"}]
                elif "INSERT INTO audit_log" in query:
                    self.audit.append(params)

            def fetchall(self):
                return self.rows

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

        class Connection:
            def __init__(self):
                self.cur = Cursor()

            def cursor(self):
                return self.cur

            def commit(self):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

        class Auth:
            def resolve(self, _token):
                return Principal("user", 1, "operator@example.test", "Operator", 5)

        conn = Connection()
        with mock.patch.object(main.container.identity, "auth_disabled", False), \
             mock.patch.object(identity_security, "authenticator", Auth()), \
             mock.patch("app.boxes.db.impl.connection.connect", return_value=conn):
            response = TestClient(main.api).get("/alerts?system_type=HVAC",
                                                 headers={"Authorization": "Bearer token"})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(len(conn.cur.audit), 1)
        self.assertEqual(conn.cur.audit[0][2], "api.access_denied")

    def test_combined_roles_do_not_open_hvac_alerts_to_a_security_user(self):
        from app import main
        from app.boxes.identity.impl.auth_service import Principal
        rows = RoleCombinationTests.ROWS

        class Cursor:
            def __init__(self):
                self.rows = []
                self.audit = []

            def execute(self, query, params=None):
                if "SELECT DISTINCT p.permission_code" in query:
                    self.rows = rows
                elif "INSERT INTO audit_log" in query:
                    self.audit.append(params)

            def fetchall(self):
                return self.rows

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

        class Connection:
            def __init__(self):
                self.cur = Cursor()

            def cursor(self):
                return self.cur

            def commit(self):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

        class Auth:
            def resolve(self, _token):
                return Principal("user", 31, "mixed@example.test", "Mixed", 5)

        conn = Connection()
        with mock.patch.object(main.container.identity, "auth_disabled", False),              mock.patch.object(identity_security, "authenticator", Auth()),              mock.patch("app.boxes.db.impl.connection.connect", return_value=conn):
            # No system filter: the merged roles would look like "all systems" and return HVAC alerts.
            response = TestClient(main.api).get("/alerts", headers={"Authorization": "Bearer token"})
        self.assertEqual(response.status_code, 403, response.text)
        self.assertIn("system", response.json()["detail"]["message"])
        self.assertEqual(conn.cur.audit[0][2], "api.access_denied")

    def test_out_of_scope_alert_is_hidden_as_not_found_and_audited(self):
        from app import main
        from app.boxes.identity.impl.auth_service import Principal

        class Cursor:
            def __init__(self):
                self.rows = []
                self.audit = []

            def execute(self, query, params=None):
                if "SELECT DISTINCT p.permission_code" in query:
                    self.rows = [{"permission_code": "alerts.view", "scope_id": 1, "building_id": 8,
                                  "system_type_code": "CCTV", "email": "scope@example.test"}]
                elif "FROM alerts al JOIN assets a" in query:
                    self.rows = [{"building_id": 8, "system_code": "HVAC"}]
                elif "INSERT INTO audit_log" in query:
                    self.audit.append(params)

            def fetchall(self):
                return self.rows

            def fetchone(self):
                return self.rows[0] if self.rows else None

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

        class Connection:
            def __init__(self):
                self.cur = Cursor()

            def cursor(self):
                return self.cur

            def commit(self):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

        class Auth:
            def resolve(self, _token):
                return Principal("user", 8, "scope@example.test", "Scoped", 5)

        conn = Connection()
        with mock.patch.object(main.container.identity, "auth_disabled", False), \
             mock.patch.object(identity_security, "authenticator", Auth()), \
             mock.patch("app.boxes.db.impl.connection.connect", return_value=conn):
            response = TestClient(main.api).get("/alerts/71", headers={"Authorization": "Bearer token"})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["detail"]["code"], "RESOURCE_NOT_FOUND")
        self.assertEqual(len(conn.cur.audit), 1)

    def test_incident_location_outside_scope_is_hidden_even_if_linked_alert_is_in_scope(self):
        from app import main
        from app.boxes.identity.impl.auth_service import Principal

        class Cursor:
            def __init__(self):
                self.rows = []
                self.one = None
                self.audit = []

            def execute(self, query, params=None):
                self.rows, self.one = [], None
                if "SELECT DISTINCT p.permission_code" in query:
                    self.rows = [{"permission_code": "incidents.view", "scope_id": 1,
                                  "building_id": 8, "system_type_code": "CCTV",
                                  "email": "scope@example.test"}]
                elif "SELECT b.building_id" in query and "FROM incidents i JOIN locations" in query:
                    self.one = {"building_id": 9}
                elif "FROM incidents i JOIN alerts al" in query:
                    self.rows = [{"building_id": 8, "system_code": "CCTV"}]
                elif "INSERT INTO audit_log" in query:
                    self.audit.append(params)

            def fetchall(self):
                return self.rows

            def fetchone(self):
                return self.one

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

        class Connection:
            def __init__(self):
                self.cur = Cursor()

            def cursor(self):
                return self.cur

            def commit(self):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

        class Auth:
            def resolve(self, _token):
                return Principal("user", 8, "scope@example.test", "Scoped", 5)

        conn = Connection()
        with mock.patch.object(main.container.identity, "auth_disabled", False), \
             mock.patch.object(identity_security, "authenticator", Auth()), \
             mock.patch("app.boxes.db.impl.connection.connect", return_value=conn):
            response = TestClient(main.api).get("/incidents/42", headers={"Authorization": "Bearer token"})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["detail"]["code"], "RESOURCE_NOT_FOUND")
        self.assertEqual(conn.cur.audit[0][2], "api.access_denied")
        self.assertEqual(conn.cur.audit[0][2], "api.access_denied")


class SocketAlertScopeTests(unittest.TestCase):
    def setUp(self):
        self.security = rbac.Authorization(7, "security@example.test", frozenset({"chat.use", "alerts.view"}),
                                           (rbac.Scope(None, "ACCESS_CONTROL"), rbac.Scope(None, "CCTV")))

    def test_socket_alert_delivery_rechecks_live_session_permission_and_scope(self):
        from app import main
        from app.boxes.identity.impl.auth_service import Principal

        class Cursor:
            def execute(self, query, params=None):
                self.params = params

            def fetchone(self):
                return {"live": True}

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

        class Connection:
            def cursor(self):
                return Cursor()

            def commit(self):
                pass

            def close(self):
                pass

        principal = Principal("user", 4, "cctv@example.test", "CCTV", 12)
        authorization = rbac.Authorization(4, "cctv@example.test", frozenset({"alerts.view"}),
                                           (rbac.Scope(8, "CCTV"),))
        with mock.patch.object(main.container.identity, "auth_disabled", False), \
             mock.patch("app.boxes.db.impl.connection.connect", return_value=Connection()), \
             mock.patch.object(rbac, "load_authorization", return_value=authorization):
            self.assertEqual(main.container.identity.alert_delivery_decision(principal, 8, "CCTV"), "allow")
            self.assertEqual(main.container.identity.alert_delivery_decision(principal, 8, "HVAC"), "scope")
            self.assertEqual(main.container.identity.alert_delivery_decision(principal, 9, "CCTV"), "scope")

    def test_service_sockets_are_rejected_without_a_db_lookup(self):
        from app import main
        from app.boxes.identity.impl.security import SERVICE_PRINCIPAL

        with mock.patch.object(main.container.identity, "auth_disabled", False), \
             mock.patch("app.boxes.db.impl.connection.connect", side_effect=AssertionError("unexpected DB lookup")):
            self.assertEqual(main.container.identity.alert_delivery_decision(SERVICE_PRINCIPAL, 8, "HVAC"), "revoke")

    def test_user_socket_connect_requires_alert_permission_and_disconnect_clears_identity(self):
        import asyncio
        from app import main
        from app.boxes.identity.impl.auth_service import Principal

        sid = "task-socket-sid"
        principal = Principal("user", 4, "cctv@example.test", "CCTV", 12)
        authorization = rbac.Authorization(4, "cctv@example.test", frozenset({"alerts.view"}),
                                           (rbac.Scope(8, "CCTV"),))
        with mock.patch.object(main.container.identity, "auth_disabled", False), \
             mock.patch.object(main.container.identity, "resolve_principal", return_value=principal), \
             mock.patch.object(main.container.identity, "load_socket_authorization", return_value=authorization):
            self.assertTrue(asyncio.run(main.api.state.live.connect(sid, {}, {"token": "session"})))
            self.assertEqual(main.api.state.live.sockets[sid], principal)
            asyncio.run(main.api.state.live.disconnect(sid))
        self.assertNotIn(sid, main.api.state.live.sockets)

    def test_live_alerts_are_emitted_only_to_connections_with_matching_scope(self):
        import asyncio
        from unittest.mock import AsyncMock, call
        from app import main
        from app.boxes.identity.impl.auth_service import Principal
        from app.boxes.identity.impl.security import SERVICE_PRINCIPAL

        user = Principal("user", 4, "cctv@example.test", "CCTV", 12)
        live = main.api.state.live
        live.sockets.clear()
        live.sockets.update({"service-token": SERVICE_PRINCIPAL, "cctv-user": user})
        self.addCleanup(live.sockets.clear)

        def decide(principal, building_id, system_code):
            if principal.kind == "service":
                return "revoke"
            return "allow" if (building_id, system_code) == (8, "CCTV") else "scope"

        alerts = [{"id": 91, "system_type": "CCTV"}, {"id": 92, "system_type": "HVAC"}]
        scopes = {91: {"building_id": 8, "system_code": "CCTV"},
                  92: {"building_id": 8, "system_code": "HVAC"}}
        with mock.patch.object(main.container.identity, "auth_disabled", False), \
             mock.patch.object(main.container.identity, "alert_delivery_decision", side_effect=decide), \
             mock.patch.object(live.sio, "emit", new_callable=AsyncMock) as emit:
            last_id = asyncio.run(live.emit_scoped(alerts, scopes))

        self.assertEqual(last_id, 92)
        self.assertEqual(emit.await_args_list, [
            call("new_alert", alerts[0], to="cctv-user"),
        ])

if __name__ == "__main__":
    unittest.main()
