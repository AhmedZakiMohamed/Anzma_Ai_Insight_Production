"""Focused non-database checks for additive current-user access output."""
import unittest

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app.api import auth_api
from app.boxes.identity.impl import auth_service, rbac
from tests.fakes.identity import FakeIdentity


class AuthorizationRoleNameTests(unittest.TestCase):
    def test_authorization_carries_sorted_unique_role_names(self):
        class Cursor:
            def execute(self, *_):
                pass

            def fetchall(self):
                return [
                    {"permission_code": "alerts.view", "scope_id": 1, "building_id": 3,
                     "system_type_code": "HVAC", "email": "operator@example.test", "role_name": "Operator"},
                    {"permission_code": "chat.use", "scope_id": 2, "building_id": 3,
                     "system_type_code": "HVAC", "email": "operator@example.test", "role_name": "Personal access"},
                    {"permission_code": "alerts.view", "scope_id": 1, "building_id": 3,
                     "system_type_code": "HVAC", "email": "operator@example.test", "role_name": "Operator"},
                ]

        result = rbac.load_authorization(Cursor(), 14)
        self.assertEqual(result.role_names, ("Operator", "Personal access"))
        self.assertEqual(result.permissions, frozenset({"alerts.view", "chat.use"}))
        self.assertEqual(result.scopes, (rbac.Scope(3, "HVAC"),))


class CurrentUserAccessResponseTests(unittest.TestCase):
    def test_auth_me_preserves_existing_fields_and_adds_effective_access(self):
        app = FastAPI()
        principal = auth_service.Principal("user", 14, "operator@example.test", "Operator")
        authz = rbac.Authorization(14, "operator@example.test", frozenset({"chat.use", "alerts.view"}),
                                   (rbac.Scope(3, "HVAC"),), ("Operator", "Personal access 14"))

        @app.middleware("http")
        async def attach_identity(request: Request, call_next):
            request.state.principal = principal
            request.state.authorization = authz
            return await call_next(request)

        app.include_router(auth_api.create_router(FakeIdentity()))
        response = TestClient(app).get("/auth/me")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual((body["kind"], body["user_id"], body["email"], body["display_name"]),
                         ("user", 14, "operator@example.test", "Operator"))
        self.assertEqual(body["user"]["user_id"], body["user_id"])
        self.assertEqual(body["roles"], ["Operator", "Personal access 14"])
        self.assertEqual(body["effective"]["permissions"], ["alerts.view", "chat.use"])
        self.assertEqual(body["effective"]["scopes"], [{"building_id": 3, "building_code": None, "system_type_code": "HVAC"}])


if __name__ == "__main__":
    unittest.main()
