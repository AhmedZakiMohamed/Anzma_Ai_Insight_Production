"""PostgreSQL tests for per-user personal RBAC roles.

Opt in only against the isolated `anzma_personal_access_test` Compose database.
"""
from __future__ import annotations

import os
import unittest
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app.api import admin_api
from app.boxes.identity.api import identity_box
from app.boxes.identity.impl import auth_service, rbac
from app.boxes.identity.impl.security import default_connection


ENABLED = (os.getenv("ANZMA_PERSONAL_ACCESS_TESTS") == "1"
           and os.getenv("PGDATABASE") in {"anzma_personal_access_test", "anzma_account_tokens_test"}
           and os.getenv("PGHOST") == "db")


@unittest.skipUnless(ENABLED, "requires an explicitly named disposable PostgreSQL test database")
class PersonalAccessPostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        conn = default_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT current_database() AS db, inet_server_port() AS port")
                identity = cur.fetchone()
                if identity["db"] != os.getenv("PGDATABASE") or identity["db"] not in {
                        "anzma_personal_access_test", "anzma_account_tokens_test"} or identity["port"] != 5432:
                    raise AssertionError(f"Refusing unexpected test database: {identity}")
                cur.execute("SELECT building_id,building_code,name FROM buildings ORDER BY building_id LIMIT 1")
                cls.building = cur.fetchone()
                cur.execute("SELECT code FROM system_types ORDER BY code LIMIT 1")
                cls.system_code = cur.fetchone()["code"]
                if not cls.building or not cls.building["building_code"] or not cls.system_code:
                    raise AssertionError("Seed scope options are required for personal access tests.")
            conn.commit()
        finally:
            conn.close()

    def setUp(self):
        self.suffix = uuid4().hex
        self.emails = [f"personal-manager-{self.suffix}@example.test",
                       f"personal-target-a-{self.suffix}@example.test",
                       f"personal-target-b-{self.suffix}@example.test"]
        self.role_ids: list[int] = []
        conn = default_connection()
        try:
            with conn.cursor() as cur:
                ids = []
                for email in self.emails:
                    cur.execute("INSERT INTO users(email,display_name,status) VALUES (%s,%s,'active') RETURNING user_id",
                                (email, "Personal access test"))
                    ids.append(cur.fetchone()["user_id"])
                self.manager_id, self.user_a, self.user_b = ids
            conn.commit()
        finally:
            conn.close()
        self.actor_permissions = {"users.manage", "roles.manage", "alerts.view", "dashboard.view", "chat.use"}
        self.actor_scopes = (rbac.Scope(None, None),)
        self.app = FastAPI()

        @self.app.middleware("http")
        async def attach_actor(request: Request, call_next):
            request.state.principal = auth_service.Principal("user", self.manager_id, self.emails[0])
            request.state.authorization = rbac.Authorization(
                self.manager_id, self.emails[0], frozenset(self.actor_permissions), self.actor_scopes,
                ("Administrator",))
            return await call_next(request)

        self.app.include_router(admin_api.create_router(identity_box(False, None)))
        self.client = TestClient(self.app)
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        conn = default_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM users WHERE email=ANY(%s)", (self.emails,))
                for role_id in self.role_ids:
                    cur.execute("DELETE FROM roles WHERE role_id=%s AND NOT is_system", (role_id,))
            conn.commit()
        finally:
            conn.close()

    def _personal_body(self, permissions=None, scopes=None):
        return {"role_ids": [], "personal": {
            "permission_codes": permissions if permissions is not None else ["alerts.view"],
            "scopes": scopes if scopes is not None else [{
                "building_code": self.building["building_code"], "system_type_code": self.system_code}]
        }}

    def _personal_role_id(self, user_id):
        conn = default_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT role_id FROM roles WHERE personal_user_id=%s", (user_id,))
                row = cur.fetchone()
                return row["role_id"] if row else None
        finally:
            conn.close()

    def test_personal_access_is_per_user_and_effectively_enforced(self):
        saved = self.client.put(f"/admin/users/{self.user_a}/access", json=self._personal_body())
        self.assertEqual(saved.status_code, 200, saved.text)
        a = self.client.get(f"/admin/users/{self.user_a}/access").json()
        b = self.client.get(f"/admin/users/{self.user_b}/access").json()
        self.assertEqual(a["personal"]["permission_codes"], ["alerts.view"])
        self.assertEqual(b["personal"]["permission_codes"], [])
        self.assertEqual(a["effective"]["permissions"], ["alerts.view"])
        self.assertEqual(b["effective"]["permissions"], [])
        conn = default_connection()
        try:
            with conn.cursor() as cur:
                auth_a = rbac.load_authorization(cur, self.user_a)
                auth_b = rbac.load_authorization(cur, self.user_b)
            self.assertIsNone(rbac.permission_denial(auth_a, "GET", "/alerts"))
            self.assertIsNotNone(rbac.permission_denial(auth_b, "GET", "/alerts"))
        finally:
            conn.close()
        changed = self.client.put(f"/admin/users/{self.user_a}/access",
                                  json=self._personal_body(["chat.use"]))
        self.assertEqual(changed.status_code, 200, changed.text)
        self.assertEqual(changed.json()["effective"]["permissions"], ["chat.use"])

    def test_effective_access_unions_shared_and_personal_roles(self):
        conn = default_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("INSERT INTO roles(name,description,is_system,created_by) "
                            "VALUES (%s,'shared personal access test',false,%s) RETURNING role_id",
                            (f"task7-shared-{self.suffix}", self.manager_id))
                role_id = cur.fetchone()["role_id"]
                self.role_ids.append(role_id)
                cur.execute("INSERT INTO role_permissions(role_id,permission_code) VALUES (%s,'alerts.view')",
                            (role_id,))
                cur.execute("INSERT INTO role_scopes(role_id,building_id,system_type_code) VALUES (%s,%s,%s)",
                            (role_id, self.building["building_id"], self.system_code))
            conn.commit()
        finally:
            conn.close()
        body = {"role_ids": [role_id], "personal": {
            "permission_codes": ["chat.use"], "scopes": [{
                "building_code": self.building["building_code"], "system_type_code": self.system_code}]}}
        response = self.client.put(f"/admin/users/{self.user_a}/access", json=body)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["effective"]["permissions"], ["alerts.view", "chat.use"])

    def test_scope_options_and_permission_catalogue_are_grouped_additively(self):
        self.actor_scopes = (rbac.Scope(self.building["building_id"], self.system_code),)
        options = self.client.get("/admin/scope-options")
        self.assertEqual(options.status_code, 200, options.text)
        self.assertEqual(options.json()["buildings"], [self.building])
        self.assertEqual(options.json()["system_types"], [{"code": self.system_code}])
        catalogue = self.client.get("/admin/permissions")
        self.assertEqual(catalogue.status_code, 200, catalogue.text)
        payload = catalogue.json()
        self.assertEqual(payload["count"], len(payload["items"]))
        self.assertEqual({row["permission_code"] for group in payload["groups"] for row in group["items"]},
                         {row["permission_code"] for row in payload["items"]})

    def test_manager_cannot_grant_unheld_permission_or_scope(self):
        self.actor_permissions = {"users.manage"}
        response = self.client.put(f"/admin/users/{self.user_a}/access",
                                   json=self._personal_body(["alerts.view"]))
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"]["code"], "PERMISSION_ESCALATION")
        self.actor_permissions = {"users.manage", "alerts.view"}
        self.actor_scopes = ()
        response = self.client.put(f"/admin/users/{self.user_a}/access",
                                   json=self._personal_body(["alerts.view"]))
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"]["code"], "ROLE_SCOPE_ESCALATION")

    def test_personal_role_is_hidden_and_cannot_be_reassigned_or_deleted(self):
        self.client.put(f"/admin/users/{self.user_a}/access", json=self._personal_body())
        role_id = self._personal_role_id(self.user_a)
        listed = self.client.get("/admin/roles")
        self.assertEqual(listed.status_code, 200)
        self.assertNotIn(role_id, {role["role_id"] for role in listed.json()["items"]})
        response = self.client.put(f"/admin/users/{self.user_b}/access",
                                   json={"role_ids": [role_id], "personal": {"permission_codes": [], "scopes": []}})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["detail"]["code"], "PERSONAL_ROLE_ASSIGNMENT")
        response = self.client.delete(f"/admin/roles/{role_id}")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["detail"]["code"], "PERSONAL_ROLE_MANAGED_SEPARATELY")
        conn = default_connection()
        try:
            with conn.cursor() as cur:
                with self.assertRaises(Exception) as caught:
                    cur.execute("INSERT INTO user_roles(user_id,role_id) VALUES (%s,%s)",
                                (self.user_b, role_id))
                self.assertEqual(getattr(caught.exception, "pgcode", None), "23514")
            conn.rollback()
        finally:
            conn.close()
        for new_owner in (self.user_b, None):
            conn = default_connection()
            try:
                with conn.cursor() as cur:
                    with self.assertRaises(Exception) as caught:
                        cur.execute("UPDATE roles SET personal_user_id=%s WHERE role_id=%s", (new_owner, role_id))
                    self.assertEqual(getattr(caught.exception, "pgcode", None), "23514")
                conn.rollback()
            finally:
                conn.close()

    def test_changes_are_audited_and_user_delete_cascades_personal_role(self):
        first = self.client.put(f"/admin/users/{self.user_a}/access", json=self._personal_body())
        self.assertEqual(first.status_code, 200, first.text)
        role_id = self._personal_role_id(self.user_a)
        changed = self.client.put(f"/admin/users/{self.user_a}/access",
                                  json=self._personal_body(["chat.use"]))
        self.assertEqual(changed.status_code, 200, changed.text)
        conn = default_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT count(*) AS n FROM audit_log WHERE actor_user_id=%s AND target_type='user' "
                            "AND target_id=%s AND action='role.permission_changed'",
                            (self.manager_id, str(self.user_a)))
                self.assertGreaterEqual(cur.fetchone()["n"], 1)
                cur.execute("SELECT count(*) AS n FROM audit_log WHERE actor_user_id=%s AND target_type='user' "
                            "AND target_id=%s AND action='role.scope_changed'",
                            (self.manager_id, str(self.user_a)))
                self.assertGreaterEqual(cur.fetchone()["n"], 1)
                cur.execute("SELECT detail FROM audit_log WHERE actor_user_id=%s AND target_type='user' "
                            "AND target_id=%s AND action='user.access_updated' ORDER BY audit_id",
                            (self.manager_id, str(self.user_a)))
                audit_rows = cur.fetchall()
                self.assertEqual(len(audit_rows), 2)
                detail = audit_rows[-1]["detail"]
                self.assertIn("before", detail)
                self.assertIn("after", detail)
                self.assertEqual(detail["before"]["personal"]["permission_codes"], ["alerts.view"])
                self.assertEqual(detail["after"]["personal"]["permission_codes"], ["chat.use"])
                self.assertTrue(detail["after"]["personal"]["scopes"])
            conn.commit()
        finally:
            conn.close()
        self.emails.remove(self.emails[1])
        conn = default_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM users WHERE user_id=%s", (self.user_a,))
                cur.execute("SELECT count(*) AS n FROM roles WHERE role_id=%s", (role_id,))
                self.assertEqual(cur.fetchone()["n"], 0)
            conn.commit()
        finally:
            conn.close()

    def test_administrator_core_permissions_are_protected_by_api_and_database(self):
        conn = default_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT role_id FROM roles WHERE is_system AND name='Administrator'")
                admin_role = cur.fetchone()["role_id"]
                cur.execute("SELECT permission_code FROM role_permissions WHERE role_id=%s", (admin_role,))
                current = {row["permission_code"] for row in cur.fetchall()}
            conn.commit()
        finally:
            conn.close()
        self.assertTrue({"users.manage", "roles.manage"}.issubset(current))
        self.actor_permissions = {"*"}
        non_core = next((code for code in sorted(current) if code not in {"users.manage", "roles.manage"}), None)
        self.assertIsNotNone(non_core)
        kept = self.client.patch(f"/admin/roles/{admin_role}", json={
            "permission_codes": sorted(current - {non_core})})
        self.assertEqual(kept.status_code, 200, kept.text)
        self.assertEqual(set(kept.json()["permission_codes"]), current - {non_core})
        restored = self.client.patch(f"/admin/roles/{admin_role}", json={"permission_codes": sorted(current)})
        self.assertEqual(restored.status_code, 200, restored.text)
        response = self.client.patch(f"/admin/roles/{admin_role}", json={
            "permission_codes": sorted(current - {"users.manage"})})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["detail"]["code"], "ADMIN_CORE_PERMISSION_REQUIRED")
        conn = default_connection()
        try:
            with conn.cursor() as cur:
                with self.assertRaises(Exception) as caught:
                    cur.execute("DELETE FROM role_permissions WHERE role_id=%s AND permission_code='users.manage'",
                                (admin_role,))
                self.assertEqual(getattr(caught.exception, "pgcode", None), "23514")
            conn.rollback()
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
