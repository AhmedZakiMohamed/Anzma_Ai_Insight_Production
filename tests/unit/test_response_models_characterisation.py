"""Characterisation of the JSON the identity and dashboard-builder routers return (no database).

Written BEFORE the Pydantic response models and kept unchanged after them: the models only type OpenAPI, so every status
code and every byte of every body below must stay as it was. The payloads are what the box (or the scripted cursor)
returns today, with real ``datetime`` objects, offsets other than UTC, nulls, an ``ipaddress`` object and unknown extra
keys; the expected bodies are written by hand as JSON text (a datetime is ``isoformat()`` with ``+00:00``, never ``Z``).
"""
import ipaddress
import json
import unittest
from datetime import datetime, timedelta, timezone

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app.api import admin_api, auth_api, dashboard_builder_api
from app.boxes.identity.impl import auth_service, rbac
from tests.fakes.identity import FakeIdentity

UTC = timezone.utc
T1 = datetime(2026, 12, 2, 10, 40, 33, 716512, tzinfo=UTC)
T2 = datetime(2026, 12, 12, 22, 32, 42, 527923, tzinfo=UTC)
T_PLUS2 = datetime(2027, 1, 5, 8, 0, 0, tzinfo=timezone(timedelta(hours=2)))
T1_S, T2_S, T_PLUS2_S = "2026-12-02T10:40:33.716512+00:00", "2026-12-12T22:32:42.527923+00:00", "2027-01-05T08:00:00+02:00"

USER = {"user_id": 7, "email": "user1@example.test", "display_name": "Person 1", "status": "active", "expires_at": None,
        "created_at": T1, "last_login_at": T2, "roles": [{"role_id": 1, "name": "Administrator"}],
        "can_disable": False, "can_delete": False, "disabled_at": None,
        "dashboards_owned": 0, "dashboards_shared": 0}   # Phase 3: additive fields, always sent by the Identity box
USER_S = {**USER, "created_at": T1_S, "last_login_at": T2_S}
USER_PENDING = {**USER, "user_id": 9, "status": "pending", "last_login_at": None, "expires_at": T_PLUS2,
                "can_disable": True, "can_delete": True, "future_field": {"kept": [1, None]}}
USER_PENDING_S = {**USER_PENDING, "created_at": T1_S, "expires_at": T_PLUS2_S}
USER_DISABLED = {**USER, "user_id": 11, "status": "disabled", "last_login_at": None, "disabled_at": T2}
USER_DISABLED_S = {**USER_DISABLED, "created_at": T1_S, "disabled_at": T2_S}

PERM = {"permission_code": "audit.view", "category": "administration", "description": "View the audit log", "is_sensitive": True}
SCOPE_ALL = {"building_code": None, "system_type_code": None}
SCOPE_ONE = {"building_code": "MAIN-TOWER", "system_type_code": "HVAC"}
ROLE = {"role_id": 1, "name": "Administrator", "description": "Full access.", "is_system": True, "created_at": T1,
        "permission_codes": ["audit.view"], "scopes": [SCOPE_ALL]}
ROLE_S = {**ROLE, "created_at": T1_S}
ROLE_NEW = {"role_id": 12, "name": "Shift lead", "description": None, "is_system": False, "permission_codes": [], "scopes": []}
ACCESS = {"role_ids": [1], "personal": {"permission_codes": ["alerts.view"], "scopes": [SCOPE_ONE]},
          "effective": {"permissions": ["alerts.view", "audit.view"], "scopes": [SCOPE_ALL, SCOPE_ONE]}}
AUDIT = {"audit_id": 266, "occurred_at": T2, "actor_user_id": 7, "actor_email": "user1@example.test",
         "action": "api.access_granted", "target_type": "api_endpoint", "target_id": "/admin/audit",
         "detail": {"method": "GET", "reason": None, "permission": "audit.view", "nested": {"n": [1, 2.5, "x", None]}},
         "source_ip": ipaddress.ip_address("192.0.2.1")}
AUDIT_S = {**AUDIT, "occurred_at": T2_S, "source_ip": "192.0.2.1"}
AUDIT_SYSTEM = {**AUDIT, "audit_id": 3, "actor_user_id": None, "actor_email": None, "action": "auth.login_failed",
                "target_type": None, "target_id": None, "detail": None, "source_ip": None}
AUDIT_SYSTEM_S = {**AUDIT_SYSTEM, "occurred_at": T2_S}
REMOVED = {"sessions": 2, "tokens": 1, "layouts": 0, "role_assignments": 1,
           "dashboards": 0, "dashboards_shared": 0, "dashboard_shares": 0,
           "personal_access": {"roles": 1, "permissions": 3, "scopes": 1}}
LINK = {"user_id": 9, "status": "pending", "url": "http://core.test/accept-invite#token=SECRET", "expires_at": T1_S,
        "email_status": "sent"}
INVITE = {"user_id": 9, "status": "pending", "invite_url": "http://core.test/accept-invite#token=SECRET",
          "expires_at": T1_S, "email_status": "sent"}

# (name, method, path, json body, FakeIdentity.results, expected body)
ADMIN_CASES = [
    ("permissions", "GET", "/admin/permissions", None,
     {"admin_list_permissions": {"items": [PERM], "count": 1, "groups": [{"category": "administration", "items": [PERM]}]}},
     {"items": [PERM], "count": 1, "groups": [{"category": "administration", "items": [PERM]}]}),
    ("roles list", "GET", "/admin/roles", None,
     {"admin_list_roles": {"items": [ROLE], "count": 1, "permission_catalogue": [PERM]}},
     {"items": [ROLE_S], "count": 1, "permission_catalogue": [PERM]}),
    ("roles create", "POST", "/admin/roles", {"name": "Shift lead"}, {"admin_create_role": ROLE_NEW}, ROLE_NEW),
    ("roles patch", "PATCH", "/admin/roles/4", {"name": "n"}, {"admin_update_role": ROLE}, ROLE_S),
    ("roles delete", "DELETE", "/admin/roles/4", None, {"admin_delete_role": {"status": "deleted", "role_id": 4}},
     {"status": "deleted", "role_id": 4}),
    ("scope options", "GET", "/admin/scope-options", None,
     {"admin_scope_options": {"buildings": [{"building_id": 1, "building_code": "MAIN-TOWER", "name": "Main Tower"}],
                              "system_types": [{"code": "HVAC"}]}},
     {"buildings": [{"building_id": 1, "building_code": "MAIN-TOWER", "name": "Main Tower"}], "system_types": [{"code": "HVAC"}]}),
    ("scope options empty", "GET", "/admin/scope-options", None,
     {"admin_scope_options": {"buildings": [], "system_types": []}}, {"buildings": [], "system_types": []}),
    ("user access get", "GET", "/admin/users/7/access", None, {"admin_get_user_access": ACCESS}, ACCESS),
    ("user access put", "PUT", "/admin/users/7/access",
     {"role_ids": [1], "personal": {"permission_codes": [], "scopes": []}}, {"admin_put_user_access": ACCESS}, ACCESS),
    ("users list", "GET", "/admin/users?limit=20", None,
     {"admin_list_users": {"items": [USER, USER_PENDING, USER_DISABLED], "total": 3, "limit": 20, "offset": 0, "next_offset": None}},
     {"items": [USER_S, USER_PENDING_S, USER_DISABLED_S], "total": 3, "limit": 20, "offset": 0, "next_offset": None}),
    ("users list paged", "GET", "/admin/users?limit=1", None,
     {"admin_list_users": {"items": [USER], "total": 3, "limit": 1, "offset": 0, "next_offset": 1}},
     {"items": [USER_S], "total": 3, "limit": 1, "offset": 0, "next_offset": 1}),
    ("users list empty", "GET", "/admin/users", None,
     {"admin_list_users": {"items": [], "total": 0, "limit": 50, "offset": 0, "next_offset": None}},
     {"items": [], "total": 0, "limit": 50, "offset": 0, "next_offset": None}),
    ("user get", "GET", "/admin/users/7", None, {"admin_get_user": USER}, USER_S),
    ("user patch", "PATCH", "/admin/users/9", {"display_name": "X"}, {"admin_update_user": USER_PENDING}, USER_PENDING_S),
    ("user disable", "POST", "/admin/users/11/disable", None, {"admin_update_user": USER_DISABLED}, USER_DISABLED_S),
    ("user enable", "POST", "/admin/users/7/enable", None, {"admin_update_user": USER}, USER_S),
    ("user delete", "DELETE", "/admin/users/9", None, {"admin_delete_user": {"status": "deleted", "user_id": 9, "removed": REMOVED}},
     {"status": "deleted", "user_id": 9, "removed": REMOVED}),
    ("audit", "GET", "/admin/audit", None,
     {"admin_list_audit": {"items": [AUDIT, AUDIT_SYSTEM], "total": 2, "limit": 50, "offset": 0, "next_offset": None}},
     {"items": [AUDIT_S, AUDIT_SYSTEM_S], "total": 2, "limit": 50, "offset": 0, "next_offset": None}),
    ("audit empty", "GET", "/admin/audit?exclude_action=api.access_granted", None,
     {"admin_list_audit": {"items": [], "total": 0, "limit": 50, "offset": 0, "next_offset": None}},
     {"items": [], "total": 0, "limit": 50, "offset": 0, "next_offset": None}),
    ("invitation create", "POST", "/admin/users/invitations",
     {"email": "new@example.test", "display_name": "New", "roles": ["Operation"]}, {"admin_create_invitation": INVITE}, INVITE),
    ("invitation resend", "POST", "/admin/users/9/invitation/resend", None, {"admin_issue_account_link": LINK}, LINK),
    ("invitation revoke", "DELETE", "/admin/users/9/invitation", None, {"admin_revoke_invitation": {"status": "revoked"}},
     {"status": "revoked"}),
    ("password reset", "POST", "/admin/users/7/password-reset", None,
     {"admin_issue_account_link": {**LINK, "user_id": 7, "status": "active",
                                   "url": "http://core.test/reset-password#token=SECRET"}},
     {**LINK, "user_id": 7, "status": "active", "url": "http://core.test/reset-password#token=SECRET"}),
]

PRINCIPAL = auth_service.Principal("user", 14, "operator@example.test", "Operator")


def _app(box, authz, db=None):
    app = FastAPI()

    @app.middleware("http")
    async def actor(request: Request, call_next):
        request.state.principal = PRINCIPAL
        request.state.authorization = authz
        return await call_next(request)

    app.include_router(admin_api.create_router(box))
    app.include_router(auth_api.create_router(box))
    if db is not None:
        app.include_router(dashboard_builder_api.create_router(db))
    return app


ADMIN = rbac.Authorization(14, "operator@example.test", frozenset({"*"}), (rbac.Scope(None, None),))


class AdminAndAuthRoutes(unittest.TestCase):
    def test_every_admin_route_returns_the_same_status_and_bytes(self):
        for name, method, path, body, results, expected in ADMIN_CASES:
            with self.subTest(name):
                client = TestClient(_app(FakeIdentity(results=results), ADMIN))
                response = client.request(method, path, json=body)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json(), expected)
                # Same keys in the same order, same null/number/string spelling (not only equal after parsing).
                self.assertEqual(response.text, json.dumps(expected, separators=(",", ":")))

    def test_permission_refusals_are_the_same_error_envelope(self):
        for name, method, path, body, results, _ in ADMIN_CASES:
            with self.subTest(name):
                client = TestClient(_app(FakeIdentity(results=results), rbac.Authorization(
                    14, "o@example.test", frozenset({"dashboard.view"}), (rbac.Scope(None, None),))))
                response = client.request(method, path, json=body)
                self.assertEqual(response.status_code, 403)
                self.assertEqual(response.json()["detail"]["code"], "AUTH_FORBIDDEN")
                self.assertEqual(set(response.json()), {"detail"})

    def test_a_box_refusal_is_still_the_refusal_json_not_a_model_error(self):
        from app.boxes.identity.api import IdentityRefusal
        box = FakeIdentity(refusals={"admin_get_user": IdentityRefusal(404, "USER_NOT_FOUND", "The user does not exist.")})
        response = TestClient(_app(box, ADMIN)).get("/admin/users/3")
        self.assertEqual((response.status_code, response.json()),
                         (404, {"detail": {"code": "USER_NOT_FOUND", "message": "The user does not exist."}}))

    def test_auth_me(self):
        authz = rbac.Authorization(14, "operator@example.test", frozenset({"chat.use", "alerts.view"}),
                                   (rbac.Scope(None, "CCTV"), rbac.Scope(3, "HVAC", "B-A")), ("Operator", "Personal access 14"))
        expected = {"kind": "user", "user_id": 14, "email": "operator@example.test", "display_name": "Operator",
                    "user": {"user_id": 14, "email": "operator@example.test", "display_name": "Operator"},
                    "roles": ["Operator", "Personal access 14"],
                    "effective": {"permissions": ["alerts.view", "chat.use"],
                                  "scopes": [{"building_id": None, "building_code": None, "system_type_code": "CCTV"},
                                             {"building_id": 3, "building_code": "B-A", "system_type_code": "HVAC"}]}}
        response = TestClient(_app(FakeIdentity(), authz)).get("/auth/me")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.text, json.dumps(expected, separators=(",", ":")))

    def test_auth_me_for_a_user_without_authorization_and_for_the_service_principal(self):
        app = FastAPI()

        @app.middleware("http")
        async def actor(request: Request, call_next):
            request.state.principal = auth_service.Principal("service", None, None, None)
            request.state.authorization = None
            return await call_next(request)

        app.include_router(auth_api.create_router(FakeIdentity()))
        response = TestClient(app).get("/auth/me")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"kind": "service", "user_id": None, "email": None, "display_name": None,
                                          "user": {"user_id": None, "email": None, "display_name": None},
                                          "roles": [], "effective": {"permissions": [], "scopes": []}})

    def test_auth_me_with_auth_disabled(self):
        app = FastAPI()
        app.include_router(auth_api.create_router(FakeIdentity()))
        response = TestClient(app).get("/auth/me")
        self.assertEqual((response.status_code, response.json()), (200, {"kind": "anonymous", "auth_disabled": True}))


class _Cursor:
    def __init__(self, db):
        self.db, self.one, self.many = db, None, []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        q = " ".join(sql.split()).lower()
        self.one, self.many = None, []
        if "from buildings" in q and "building_code=" not in q:
            self.many = [{"building_id": 7, "building_code": "MAIN-TOWER"}]
        elif "select role_id from user_roles" in q:
            self.many = [{"role_id": 1}]
        # The legacy /layout routes now read and write the caller's DEFAULT dashboard (migration 028); their answers are unchanged.
        elif "select layout_json from dashboards where owner_user_id=%s and is_default" in q:
            self.one = self.db.user_layout
        elif "select user_id from users where user_id=%s for update" in q:
            self.one = {"user_id": 14}
        elif "select dashboard_id, layout_json from dashboards where owner_user_id=%s and is_default for update" in q:
            self.one = {"dashboard_id": 1, "layout_json": self.db.user_layout["layout_json"]} if self.db.user_layout else None
        elif "select dashboard_id from dashboards where owner_user_id=%s order by is_default desc limit 2" in q:
            self.many = [{"dashboard_id": 1}] if self.db.user_layout else []
        elif q.startswith("update dashboards set layout_json"):
            self.one = {"layout_json": json.loads(params[0])}
        elif q.startswith("insert into dashboards"):
            self.one = {"layout_json": json.loads(params[2])}
        elif q.startswith("delete from dashboards"):
            pass
        elif "select layout_json from dashboard_layouts where role_id" in q:
            self.one = self.db.role_layout
        elif "select code from system_types" in q:
            self.one = {"code": params[0]}
        elif "select building_id from buildings" in q:
            self.one = {"building_id": 7}
        else:
            raise AssertionError(f"unexpected SQL: {sql}")

    def fetchone(self):
        return self.one

    def fetchall(self):
        return self.many


class _Conn:
    def __init__(self, db):
        self.db = db

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self):
        return _Cursor(self.db)

    def close(self):
        pass


class _Db:
    user_layout = None
    role_layout = None

    def connection(self):
        return _Conn(self)


def _layout(*items, theme="dark"):
    return {"version": 1, "theme": theme, "widgets": list(items)}


def _v2(layout):
    return {**layout, "version": 2, "filters": {},
            "widgets": [{"widget_id": w["widget_id"], "instance_id": w["widget_id"],
                        **{k: v for k, v in w.items() if k != "widget_id"}} for w in layout["widgets"]]}


def _w(widget_id, x=0, y=0, w=6, h=4, config=None):
    return {"widget_id": widget_id, "x": x, "y": y, "w": w, "h": h, "config": {} if config is None else config}


BUILDER_AUTHZ = rbac.Authorization(14, "operator@example.test",
                                   frozenset({"dashboard.view", "dashboard.customize", "alerts.view", "equipment.view"}),
                                   (rbac.Scope(7, "HVAC"),))


class DashboardBuilderRoutes(unittest.TestCase):
    def client(self, db=None, authz=BUILDER_AUTHZ):
        return TestClient(_app(FakeIdentity(), authz, db or _Db()))

    def check(self, response, expected, status=200):
        self.assertEqual(response.status_code, status, response.text)
        self.assertEqual(response.json(), expected)
        self.assertEqual(response.text, json.dumps(expected, separators=(",", ":")))

    def test_widgets(self):
        scope = [{"building_id": 7, "building_code": "MAIN-TOWER", "system_type": "HVAC"}]
        self.check(self.client().get("/api/v1/dashboard/widgets"), {"widgets": [
            {"widget_id": "overview", "title": "Overview", "required_permission": "dashboard.view", "scopes": scope},
            {"widget_id": "trends", "title": "Trends", "required_permission": "dashboard.view", "scopes": scope},
            {"widget_id": "equipment_health", "title": "Equipment health", "required_permission": "equipment.view", "scopes": scope},
            {"widget_id": "alerts", "title": "Alerts", "required_permission": "alerts.view", "scopes": scope}]})

    def test_widgets_for_an_all_scope_user_and_for_none(self):
        everything = rbac.Authorization(14, "o@example.test", frozenset({"dashboard.view"}), (rbac.Scope(None, None),))
        body = self.client(authz=everything).get("/api/v1/dashboard/widgets").json()
        self.assertEqual(body["widgets"][0]["scopes"], [{"building_id": None, "building_code": None, "system_type": None}])
        nothing = rbac.Authorization(14, "o@example.test", frozenset({"dashboard.view"}), ())
        self.check(self.client(authz=nothing).get("/api/v1/dashboard/widgets"), {"widgets": []})

    def test_layout_default_without_a_saved_role_layout_is_built_from_the_catalogue(self):
        self.check(self.client().get("/api/v1/dashboard/layout/default"), {"layout": _layout(
            _w("overview", 0, 0), _w("trends", 6, 0), _w("equipment_health", 0, 4), _w("alerts", 6, 4), theme="system")})

    def test_layout_default_from_a_saved_role_layout_keeps_its_theme_and_config(self):
        db = _Db()
        db.role_layout = {"layout_json": _layout(_w("overview", 0, 0, 6, 4, {"hours": 24}), _w("alerts", 6, 0), theme="light")}
        self.check(self.client(db).get("/api/v1/dashboard/layout/default"), {"layout": _layout(
            _w("overview", 0, 0, config={"hours": 24}), _w("alerts", 6, 0), theme="light")})

    def test_layout_without_a_user_layout_is_the_role_default(self):
        self.check(self.client().get("/api/v1/dashboard/layout"), {"layout": _layout(
            _w("overview", 0, 0), _w("trends", 6, 0), _w("equipment_health", 0, 4), _w("alerts", 6, 4), theme="system"),
            "source": "role_default"})

    def test_layout_with_a_saved_user_layout(self):
        db = _Db()
        db.user_layout = {"layout_json": _layout(_w("overview", 0, 0, 12, 4, {"hours": 6}), _w("chat", 0, 4))}
        # A stored version 1 layout is read as version 2 (instance id = widget type, empty filters); the content is unchanged.
        self.check(self.client(db).get("/api/v1/dashboard/layout"),
                   {"layout": _v2(_layout(_w("overview", 0, 0, 12, 4, {"hours": 6}))), "source": "user"})

    def test_save_layout(self):
        body = _layout(_w("overview", 0, 0, 6, 4, {"hours": 24, "system_type": "hvac", "building_code": "MAIN-TOWER"}), _w("alerts", 6, 0))
        expected = _layout(_w("overview", 0, 0, 6, 4, {"hours": 24, "system_type": "HVAC", "building_code": "MAIN-TOWER"}), _w("alerts", 6, 0))
        # A user layout is always stored (and answered) as version 2.
        self.check(self.client().put("/api/v1/dashboard/layout", json=body), {"layout": _v2(expected), "source": "user"})

    def test_restore_default(self):
        self.check(self.client().post("/api/v1/dashboard/layout/restore-default"), {"layout": _layout(
            _w("overview", 0, 0), _w("trends", 6, 0), _w("equipment_health", 0, 4), _w("alerts", 6, 4), theme="system"),
            "source": "role_default"})

    def test_refusals_keep_their_status_and_text(self):
        client = self.client(authz=rbac.Authorization(14, "o@example.test", frozenset({"dashboard.view"}), (rbac.Scope(None, None),)))
        response = client.put("/api/v1/dashboard/layout", json=_layout())
        self.assertEqual((response.status_code, response.json()),
                         (403, {"detail": "Dashboard customization is not permitted."}))
        response = self.client().put("/api/v1/dashboard/layout", json=_layout(_w("overview"), _w("overview", 6, 0)))
        self.assertEqual((response.status_code, response.json()), (422, {"detail": "Duplicate dashboard widget: overview."}))


if __name__ == "__main__":
    unittest.main()
