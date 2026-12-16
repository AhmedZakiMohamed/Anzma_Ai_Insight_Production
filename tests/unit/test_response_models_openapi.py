"""OpenAPI side of app/api/response_models.py: every in-scope route has a typed 200 body, the request schemas are untouched, and the
models never drop or reshape what a handler returns (the byte-level checks are in test_response_models_characterisation.py)."""
import unittest
from datetime import datetime, timezone

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import response_models as models
from tests.fakes.identity import FakeIdentity
from tests.unit.test_response_models_characterisation import ADMIN, _app, _Db

IN_SCOPE = {
    ("get", "/auth/me"), ("get", "/admin/permissions"), ("get", "/admin/roles"), ("post", "/admin/roles"),
    ("patch", "/admin/roles/{role_id}"), ("delete", "/admin/roles/{role_id}"), ("get", "/admin/scope-options"),
    ("get", "/admin/users"), ("get", "/admin/users/{user_id}"), ("patch", "/admin/users/{user_id}"),
    ("delete", "/admin/users/{user_id}"), ("get", "/admin/users/{user_id}/access"), ("put", "/admin/users/{user_id}/access"),
    ("post", "/admin/users/{user_id}/disable"), ("post", "/admin/users/{user_id}/enable"),
    ("post", "/admin/users/invitations"), ("post", "/admin/users/{user_id}/invitation/resend"),
    ("delete", "/admin/users/{user_id}/invitation"), ("post", "/admin/users/{user_id}/password-reset"),
    ("get", "/admin/audit"), ("get", "/api/v1/dashboard/widgets"), ("get", "/api/v1/dashboard/layout"),
    ("put", "/api/v1/dashboard/layout"), ("post", "/api/v1/dashboard/layout/restore-default"),
    ("get", "/api/v1/dashboard/layout/default"),
}
REQUEST_MODELS = {"DashboardLayout", "DeleteUserConfirmation", "InviteRequest", "LoginRequest", "PersonalAccessInput", "RoleCreate",
                  "RoleScopeInput", "RoleUpdate", "UserAccessUpdate", "UserUpdate", "WidgetSpec"}


class OpenApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = _app(FakeIdentity(), ADMIN, _Db()).openapi()

    def test_every_route_in_scope_has_a_typed_200_response(self):
        for method, path in sorted(IN_SCOPE):
            with self.subTest(f"{method} {path}"):
                schema = self.spec["paths"][path][method]["responses"]["200"]["content"]["application/json"]["schema"]
                self.assertTrue(schema.get("$ref") or schema.get("anyOf"), schema)

    def test_response_models_do_not_rename_the_request_schemas(self):
        names = set(self.spec["components"]["schemas"])
        self.assertTrue(REQUEST_MODELS <= names)
        self.assertFalse([n for n in names if n.endswith(("-Input", "-Output"))])

    def test_datetimes_are_documented_as_date_time_strings(self):
        user = self.spec["components"]["schemas"]["AdminUserResponse"]["properties"]["created_at"]
        self.assertIn({"type": "string", "format": "date-time"}, user.get("anyOf", [user]))


class NoReshapingTests(unittest.TestCase):
    def test_unknown_fields_survive_and_a_datetime_extra_is_written_like_before(self):
        app = FastAPI()
        when = datetime(2026, 12, 2, 10, 40, 33, tzinfo=timezone.utc)

        @app.get("/x", response_model=models.AdminUserDeletedResponse)
        def x():
            return {"status": "deleted", "user_id": 1, "future": {"a": [1, None]}, "at": when,
                    "removed": {"sessions": 0, "tokens": 0, "layouts": 0, "role_assignments": 0,
                                "personal_access": {"roles": 0, "permissions": 0, "scopes": 0}, "new_counter": 5}}

        body = TestClient(app).get("/x").json()
        self.assertEqual(body["future"], {"a": [1, None]})
        self.assertEqual(body["at"], "2026-12-02T10:40:33+00:00")
        self.assertEqual(body["removed"]["new_counter"], 5)

    def test_a_missing_optional_field_is_not_invented(self):
        app = FastAPI()

        @app.get("/x", response_model=models.AdminRoleCreatedResponse)
        def x():
            return {"role_id": 1, "name": "n", "description": None, "is_system": False, "permission_codes": [], "scopes": []}

        self.assertNotIn("created_at", TestClient(app).get("/x").json())


if __name__ == "__main__":
    unittest.main()
