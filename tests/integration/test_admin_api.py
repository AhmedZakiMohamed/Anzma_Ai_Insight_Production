"""Real PostgreSQL checks for the role/user/audit administration API.

Opt in only on the named disposable database with PGHOST=db.
"""
from __future__ import annotations

import os
import secrets
import unittest
from uuid import uuid4
from unittest import mock

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app.api import admin_api, auth_api
from app.boxes.identity.api import identity_box
from app.boxes.identity.impl import admin as identity_admin
from app.boxes.identity.impl import account_tokens, auth_service, rbac
from app.boxes.identity.impl.passwords import hash_password
from app.boxes.identity.impl.security import default_connection


ENABLED = (os.getenv("ANZMA_ADMIN_API_TESTS") == "1"
           and os.getenv("PGDATABASE") == "anzma_admin_api_test"
           and os.getenv("PGHOST") == "db")


@unittest.skipUnless(ENABLED, "requires isolated PostgreSQL: PGHOST=db, PGDATABASE=anzma_admin_api_test")
class AdminApiPostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.suffix = uuid4().hex
        cls.admin_email = f"task6-admin-{cls.suffix}@example.test"
        conn = default_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT current_database() AS name")
                identity = cur.fetchone()
                if identity["name"] != "anzma_admin_api_test":
                    raise AssertionError(f"Refusing unexpected integration database: {identity['name']}")
                cur.execute("SELECT role_id FROM roles WHERE is_system AND name='Administrator'")
                cls.admin_role_id = cur.fetchone()["role_id"]
                cur.execute("SELECT user_id,email FROM users WHERE email LIKE 'task6-admin-%@example.test' ORDER BY user_id")
                existing_actors = cur.fetchall()
                if existing_actors:
                    cls.admin_id, cls.admin_email = existing_actors[0]["user_id"], existing_actors[0]["email"]
                    # This opt-in database is disposable; remove only this test's prior actors so the
                    # last-administrator test remains deterministic on repeat runs.
                    for prior in existing_actors[1:]:
                        cur.execute("DELETE FROM users WHERE user_id=%s", (prior["user_id"],))
                else:
                    cur.execute("""INSERT INTO users(email,display_name,status)
                                   VALUES (%s,'Task 6 integration actor','active') RETURNING user_id""",
                                (cls.admin_email,))
                    cls.admin_id = cur.fetchone()["user_id"]
                    cur.execute("INSERT INTO user_roles(user_id,role_id) VALUES (%s,%s)",
                                (cls.admin_id, cls.admin_role_id))
                cur.execute("""SELECT count(DISTINCT u.user_id) AS n FROM users u
                                JOIN user_roles ur USING(user_id) JOIN roles r USING(role_id)
                                WHERE u.status='active' AND r.is_system AND r.name='Administrator'""")
                if cur.fetchone()["n"] != 1:
                    raise AssertionError("Disposable admin API test DB must contain only the test Administrator.")
            conn.commit()
        finally:
            conn.close()

    def setUp(self):
        self.emails: list[str] = []
        self.role_ids: list[int] = []
        self.actor_permissions = frozenset({"*"})
        self.actor_scopes = (rbac.Scope(None, None),)
        app = FastAPI()

        @app.middleware("http")
        async def attach_admin(request: Request, call_next):
            request.state.principal = auth_service.Principal("user", self.admin_id, self.admin_email)
            request.state.authorization = rbac.Authorization(
                self.admin_id, self.admin_email, self.actor_permissions, self.actor_scopes)
            return await call_next(request)

        identity = identity_box(False, None)
        app.include_router(admin_api.create_router(identity))
        app.include_router(auth_api.create_router(identity))
        self.client = TestClient(app)
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        conn = default_connection()
        try:
            with conn.cursor() as cur:
                for email in self.emails:
                    cur.execute("DELETE FROM users WHERE email=%s", (email,))
                for role_id in self.role_ids:
                    cur.execute("DELETE FROM roles WHERE role_id=%s AND NOT is_system", (role_id,))
            conn.commit()
        finally:
            conn.close()

    def _new_user(self, *, status: str = "pending", password: str | None = None) -> tuple[int, str]:
        email = f"task6-user-{uuid4().hex}@example.test"
        self.emails.append(email)
        conn = default_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("""INSERT INTO users(email,display_name,password_hash,auth_provider,status)
                               VALUES (%s,'Task 6 API user',%s,'local',%s) RETURNING user_id""",
                            (email, hash_password(password) if password else None, status))
                user_id = cur.fetchone()["user_id"]
            conn.commit()
        finally:
            conn.close()
        return user_id, email

    def _new_role(self) -> int:
        response = self.client.post("/admin/roles", json={"name": f"Task 6 {uuid4().hex}"})
        self.assertEqual(response.status_code, 200, response.text)
        role_id = response.json()["role_id"]
        self.role_ids.append(role_id)
        return role_id

    def test_empty_role_grant_scope_assign_and_transactional_audit(self):
        role_id = self._new_role()
        role = self.client.get("/admin/roles").json()
        empty = next(item for item in role["items"] if item["role_id"] == role_id)
        self.assertEqual(empty["permission_codes"], [])
        self.assertEqual(empty["scopes"], [])

        conn = default_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT building_id,building_code FROM buildings WHERE building_code IS NOT NULL ORDER BY building_id LIMIT 1")
                building = cur.fetchone()
                building_code = building["building_code"]
        finally:
            conn.close()
        changed = self.client.patch(f"/admin/roles/{role_id}", json={
            "permission_codes": ["dashboard.view"],
            "scopes": [{"building_code": building_code, "system_type_code": "HVAC"}],
        })
        self.assertEqual(changed.status_code, 200, changed.text)
        self.assertEqual(changed.json()["permission_codes"], ["dashboard.view"])
        self.assertEqual(changed.json()["scopes"], [{"building_code": building_code, "system_type_code": "HVAC"}])

        user_id, _ = self._new_user()
        assigned = self.client.patch(f"/admin/users/{user_id}", json={"status": "active", "role_ids": [role_id]})
        self.assertEqual(assigned.status_code, 200, assigned.text)
        self.assertEqual([r["role_id"] for r in assigned.json()["roles"]], [role_id])
        conn = default_connection()
        try:
            with conn.cursor() as cur:
                effective = rbac.load_authorization(cur, user_id)
        finally:
            conn.close()
        self.assertEqual(effective.permissions, frozenset({"dashboard.view"}))
        self.assertTrue(effective.allows_scope(building["building_id"], "HVAC"))
        self.assertFalse(effective.allows_scope(building["building_id"] + 99999, "HVAC"))

        for target_type, target_id, actions in (
            ("role", str(role_id), {"role.created", "role.updated"}),
            ("user", str(user_id), {"user.enabled"}),
        ):
            audit = self.client.get("/admin/audit", params={"target_type": target_type, "target_id": target_id,
                                                              "limit": 10, "offset": 0})
            self.assertEqual(audit.status_code, 200, audit.text)
            self.assertTrue(actions.issubset({item["action"] for item in audit.json()["items"]}), audit.text)
            self.assertEqual(audit.json()["total"], len(audit.json()["items"]))

        first = self.client.get("/admin/audit", params={"target_type": "role", "target_id": str(role_id),
                                                          "limit": 1, "offset": 0}).json()
        second = self.client.get("/admin/audit", params={"target_type": "role", "target_id": str(role_id),
                                                           "limit": 1, "offset": 1}).json()
        self.assertEqual((first["total"], first["next_offset"], len(first["items"])), (4, 1, 1))
        self.assertEqual((second["total"], second["next_offset"], len(second["items"])), (4, 2, 1))
        self.assertNotEqual(first["items"][0]["audit_id"], second["items"][0]["audit_id"])
        all_role_audit = self.client.get("/admin/audit", params={"target_type": "role", "target_id": str(role_id),
                                                                  "limit": 10, "offset": 0}).json()
        self.assertEqual({item["action"] for item in all_role_audit["items"]},
                         {"role.created", "role.permission_changed", "role.scope_changed", "role.updated"})
        filtered = self.client.get("/admin/audit", params={"target_type": "role", "target_id": str(role_id),
                                                             "action": "role.updated"})
        self.assertEqual([item["action"] for item in filtered.json()["items"]], ["role.updated"])

        base = {"target_type": "role", "target_id": str(role_id)}
        hidden = self.client.get("/admin/audit", params={**base, "limit": 1, "exclude_action": ["role.updated", "role.created"]}).json()
        self.assertEqual((hidden["total"], hidden["next_offset"]), (2, 1))
        rest = self.client.get("/admin/audit", params={**base, "exclude_action": ["role.updated", "role.created"]}).json()
        self.assertEqual({item["action"] for item in rest["items"]}, {"role.permission_changed", "role.scope_changed"})
        both = self.client.get("/admin/audit", params={**base, "action": "role.updated", "exclude_action": "role.updated"}).json()
        self.assertEqual((both["items"], both["total"], both["next_offset"]), ([], 0, None))

    def test_failed_audit_insert_rolls_back_role_mutation(self):
        name = f"Task 6 rollback {uuid4().hex}"
        with mock.patch.object(identity_admin, "_audit", side_effect=RuntimeError("audit test failure")):
            with self.assertRaisesRegex(RuntimeError, "audit test failure"):
                self.client.post("/admin/roles", json={"name": name})
        conn = default_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT count(*) AS n FROM roles WHERE lower(name)=lower(%s)", (name,))
                self.assertEqual(cur.fetchone()["n"], 0)
        finally:
            conn.close()

    def test_fixed_permission_catalogue_and_system_role_protection(self):
        catalogue = self.client.get("/admin/permissions")
        self.assertEqual(catalogue.status_code, 200, catalogue.text)
        self.assertEqual(catalogue.json()["count"], 21)
        role_id = self._new_role()
        invalid = self.client.patch(f"/admin/roles/{role_id}", json={"permission_codes": ["invented.permission"]})
        self.assertEqual(invalid.status_code, 422, invalid.text)
        duplicate = self.client.post("/admin/roles", json={"name": "Task 6 unique duplicate"})
        self.assertEqual(duplicate.status_code, 200, duplicate.text)
        duplicate_id = duplicate.json()["role_id"]
        self.role_ids.append(duplicate_id)
        conflict = self.client.post("/admin/roles", json={"name": " task 6 unique duplicate "})
        self.assertEqual(conflict.status_code, 409, conflict.text)

        conn = default_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT role_id FROM roles WHERE is_system AND name='Security'")
                system_id = cur.fetchone()["role_id"]
                cur.execute("SELECT permission_code FROM role_permissions WHERE role_id=%s ORDER BY permission_code",
                            (system_id,))
                original_permissions = [row["permission_code"] for row in cur.fetchall()]
        finally:
            conn.close()
        editable = self.client.patch(f"/admin/roles/{system_id}", json={"permission_codes": original_permissions})
        self.assertEqual(editable.status_code, 200, editable.text)
        self.assertTrue(editable.json()["is_system"])
        self.assertEqual(editable.json()["permission_codes"], original_permissions)
        self.assertEqual(self.client.patch(f"/admin/roles/{system_id}", json={"name": "Renamed Security"}).status_code, 409)
        self.assertEqual(self.client.delete(f"/admin/roles/{system_id}").status_code, 409)

    def test_user_lifecycle_and_last_administrator_protection(self):
        self_admin = self.client.get(f"/admin/users/{self.admin_id}")
        self.assertEqual(self_admin.status_code, 200, self_admin.text)
        self.assertFalse(self_admin.json()["can_disable"])
        self.assertFalse(self_admin.json()["can_delete"])
        user_id, _ = self._new_user()
        enabled = self.client.patch(f"/admin/users/{user_id}", json={"status": "active"})
        self.assertEqual(enabled.status_code, 200, enabled.text)
        disabled = self.client.patch(f"/admin/users/{user_id}", json={"status": "disabled"})
        self.assertEqual(disabled.status_code, 200, disabled.text)
        self.assertEqual(disabled.json()["status"], "disabled")
        self.assertIsNotNone(disabled.json()["disabled_at"])
        self.assertFalse(disabled.json()["can_disable"])
        reenabled = self.client.post(f"/admin/users/{user_id}/enable")
        self.assertEqual(reenabled.status_code, 200, reenabled.text)
        self.assertEqual(self.client.post(f"/admin/users/{user_id}/enable").status_code, 200)
        active_delete = self.client.request("DELETE", f"/admin/users/{user_id}", json={"confirm_email": reenabled.json()["email"]})
        self.assertEqual(active_delete.status_code, 409, active_delete.text)
        self.assertEqual(active_delete.json()["detail"]["code"], "USER_MUST_BE_DISABLED_FIRST")
        disabled_again = self.client.post(f"/admin/users/{user_id}/disable")
        self.assertEqual(disabled_again.status_code, 200, disabled_again.text)
        missing_confirmation = self.client.delete(f"/admin/users/{user_id}")
        self.assertEqual(missing_confirmation.status_code, 422, missing_confirmation.text)
        self.assertEqual(missing_confirmation.json()["detail"]["code"], "DELETE_CONFIRMATION_REQUIRED")
        wrong_confirmation = self.client.request("DELETE", f"/admin/users/{user_id}", json={"confirm_email": "wrong@example.test"})
        self.assertEqual(wrong_confirmation.status_code, 422, wrong_confirmation.text)
        self.assertEqual(wrong_confirmation.json()["detail"]["code"], "DELETE_CONFIRMATION_REQUIRED")
        deleted = self.client.request("DELETE", f"/admin/users/{user_id}", json={"confirm_email": f" {reenabled.json()['email'].upper()} "})
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertEqual(deleted.json()["status"], "deleted")
        self.assertIn("removed", deleted.json())
        self.assertEqual(self.client.get(f"/admin/users/{user_id}").status_code, 404)
        self.assertEqual(self.client.patch(f"/admin/users/{self.admin_id}", json={"status": "disabled"}).json()["detail"]["code"],
                         "CANNOT_MODIFY_SELF")
        self.assertEqual(self.client.post(f"/admin/users/{self.admin_id}/disable").json()["detail"]["code"],
                         "CANNOT_MODIFY_SELF")
        self.assertEqual(self.client.request("DELETE", f"/admin/users/{self.admin_id}",
                                             json={"confirm_email": self.admin_email}).json()["detail"]["code"],
                         "CANNOT_MODIFY_SELF")

        # Preserve the DB last-Administrator guard for a distinct target user.
        last_admin_id, last_admin_email = self._new_user(status="active")
        conn = default_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("INSERT INTO user_roles(user_id,role_id) VALUES (%s,%s)",
                            (last_admin_id, self.admin_role_id))
                cur.execute("DELETE FROM user_roles WHERE user_id=%s AND role_id=%s",
                            (self.admin_id, self.admin_role_id))
            conn.commit()
        finally:
            conn.close()
        try:
            last_admin_delete = self.client.request("DELETE", f"/admin/users/{last_admin_id}",
                                                    json={"confirm_email": last_admin_email})
            self.assertEqual(last_admin_delete.status_code, 409, last_admin_delete.text)
            self.assertEqual(last_admin_delete.json()["detail"]["code"], "LAST_ADMINISTRATOR")
            last_admin_disable = self.client.post(f"/admin/users/{last_admin_id}/disable")
            self.assertEqual(last_admin_disable.status_code, 409, last_admin_disable.text)
            self.assertEqual(last_admin_disable.json()["detail"]["code"], "LAST_ADMINISTRATOR")
        finally:
            conn = default_connection()
            try:
                with conn.cursor() as cur:
                    cur.execute("INSERT INTO user_roles(user_id,role_id) VALUES (%s,%s) ON CONFLICT DO NOTHING",
                                (self.admin_id, self.admin_role_id))
                    cur.execute("DELETE FROM users WHERE user_id=%s", (last_admin_id,))
                conn.commit()
            finally:
                conn.close()

        pending_id, _ = self._new_user()
        filtered = self.client.get("/admin/users", params={"q": "task6-user-", "status": "pending",
                                                             "limit": 1, "offset": 0})
        self.assertEqual(filtered.status_code, 200, filtered.text)
        self.assertEqual(filtered.json()["limit"], 1)
        self.assertEqual(filtered.json()["offset"], 0)
        self.assertEqual(filtered.json()["total"], 1)
        self.assertEqual(filtered.json()["items"][0]["user_id"], pending_id)
        self.assertTrue(filtered.json()["items"][0]["can_disable"])
        self.assertTrue(filtered.json()["items"][0]["can_delete"])

    def test_disable_revokes_access_credentials_and_enable_restores_access(self):
        password = "existing account passphrase 2026"
        user_id, email = self._new_user(status="active", password=password)
        conn = default_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT role_id FROM roles WHERE is_system AND name='Security'")
                security_role_id = cur.fetchone()["role_id"]
                cur.execute("SELECT building_code FROM buildings WHERE building_code IS NOT NULL ORDER BY building_id LIMIT 1")
                building_code = cur.fetchone()["building_code"]
            conn.commit()
        finally:
            conn.close()

        pending_id, pending_email = self._new_user()
        pending_delete = self.client.request("DELETE", f"/admin/users/{pending_id}",
                                             json={"confirm_email": pending_email})
        self.assertEqual(pending_delete.status_code, 200, pending_delete.text)
        self.assertEqual(pending_delete.json()["status"], "deleted")

        access = self.client.put(f"/admin/users/{user_id}/access", json={
            "role_ids": [security_role_id],
            "personal": {"permission_codes": ["dashboard.view"],
                         "scopes": [{"building_code": building_code, "system_type_code": "HVAC"}]},
        })
        self.assertEqual(access.status_code, 200, access.text)
        before_access = self.client.get(f"/admin/users/{user_id}/access").json()

        conn = default_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("INSERT INTO dashboard_layouts(user_id,layout_json,created_by) VALUES (%s,%s::jsonb,%s)",
                            (user_id, '{"widgets":["alerts"]}', self.admin_id))
                issued = account_tokens.issue(cur, user_id=user_id, purpose="password_reset", created_by=self.admin_id)
                account_tokens.issue(cur, user_id=user_id, purpose="invite", created_by=self.admin_id)
                cur.execute("""INSERT INTO audit_log(actor_user_id,actor_email,action,target_type,target_id,detail)
                               VALUES (%s,%s,'test.before_disable','user',%s,'{}'::jsonb)""",
                            (self.admin_id, self.admin_email, str(user_id)))
            conn.commit()
        finally:
            conn.close()

        login = self.client.post("/auth/login", json={"email": email, "password": password})
        self.assertEqual(login.status_code, 200, login.text)
        old_session = login.cookies[auth_api.SESSION_COOKIE]
        conn = default_connection()
        try:
            with conn.cursor() as cur:
                self.assertIsNotNone(auth_service.resolve_session(cur, old_session))
                cur.execute("""SELECT (SELECT count(*) FROM user_roles WHERE user_id=%s) AS assignments,
                                     (SELECT count(*) FROM dashboard_layouts WHERE user_id=%s) AS layouts,
                                     (SELECT count(*) FROM roles WHERE personal_user_id=%s) AS personal_roles,
                                     (SELECT count(*) FROM role_permissions rp JOIN roles r USING(role_id)
                                       WHERE r.personal_user_id=%s) AS personal_permissions,
                                     (SELECT count(*) FROM role_scopes rs JOIN roles r USING(role_id)
                                       WHERE r.personal_user_id=%s) AS personal_scopes""",
                            (user_id, user_id, user_id, user_id, user_id))
                counts_before = dict(cur.fetchone())
        finally:
            conn.close()

        disabled = self.client.post(f"/admin/users/{user_id}/disable")
        self.assertEqual(disabled.status_code, 200, disabled.text)
        self.assertEqual(disabled.json()["status"], "disabled")
        self.assertFalse(disabled.json()["can_disable"])
        self.assertTrue(disabled.json()["can_delete"])
        self.assertIsNotNone(disabled.json()["disabled_at"])
        listed_disabled = self.client.get("/admin/users", params={"status": "disabled", "q": email})
        self.assertEqual(listed_disabled.status_code, 200, listed_disabled.text)
        listed = listed_disabled.json()["items"]
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["user_id"], user_id)
        self.assertIn("can_disable", listed[0])
        self.assertIn("can_delete", listed[0])
        self.assertIsNotNone(listed[0]["disabled_at"])
        repeated_disable = self.client.post(f"/admin/users/{user_id}/disable")
        self.assertEqual(repeated_disable.status_code, 200, repeated_disable.text)
        self.assertEqual(repeated_disable.json()["status"], "disabled")
        denied_login = self.client.post("/auth/login", json={"email": email, "password": password})
        self.assertEqual(denied_login.status_code, 403, denied_login.text)
        self.assertEqual(denied_login.json()["detail"]["code"], "AUTH_ACCOUNT_DISABLED")
        denied_reset = self.client.post("/auth/reset-password", json={
            "token": issued.raw_token, "password": "replacement passphrase 2026"})
        self.assertEqual(denied_reset.status_code, 400, denied_reset.text)
        self.assertEqual(denied_reset.json()["detail"]["code"], "ACCOUNT_TOKEN_INVALID")

        conn = default_connection()
        try:
            with conn.cursor() as cur:
                self.assertIsNone(auth_service.resolve_session(cur, old_session))
                cur.execute("""SELECT (SELECT count(*) FROM user_roles WHERE user_id=%s) AS assignments,
                                     (SELECT count(*) FROM dashboard_layouts WHERE user_id=%s) AS layouts,
                                     (SELECT count(*) FROM roles WHERE personal_user_id=%s) AS personal_roles,
                                     (SELECT count(*) FROM role_permissions rp JOIN roles r USING(role_id)
                                       WHERE r.personal_user_id=%s) AS personal_permissions,
                                     (SELECT count(*) FROM role_scopes rs JOIN roles r USING(role_id)
                                       WHERE r.personal_user_id=%s) AS personal_scopes""",
                            (user_id, user_id, user_id, user_id, user_id))
                self.assertEqual(dict(cur.fetchone()), counts_before)
                cur.execute("SELECT count(*) AS n FROM account_tokens WHERE user_id=%s AND revoked_at IS NOT NULL",
                            (user_id,))
                self.assertEqual(cur.fetchone()["n"], 2)
                cur.execute("SELECT count(*) AS n FROM audit_log WHERE target_type='user' AND target_id=%s "
                            "AND action='test.before_disable'", (str(user_id),))
                self.assertEqual(cur.fetchone()["n"], 1)
        finally:
            conn.close()

        enabled = self.client.post(f"/admin/users/{user_id}/enable")
        self.assertEqual(enabled.status_code, 200, enabled.text)
        self.assertEqual(enabled.json()["status"], "active")
        self.assertEqual(self.client.post(f"/admin/users/{user_id}/enable").status_code, 200)
        self.assertEqual(self.client.get(f"/admin/users/{user_id}/access").json(), before_access)
        conn = default_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT layout_json FROM dashboard_layouts WHERE user_id=%s", (user_id,))
                self.assertEqual(cur.fetchone()["layout_json"], {"widgets": ["alerts"]})
        finally:
            conn.close()

    def test_delete_is_guarded_audited_and_reports_cascades(self):
        user_id, email = self._new_user()
        self.assertEqual(self.client.request("DELETE", f"/admin/users/{user_id}").json()["detail"]["code"],
                         "DELETE_CONFIRMATION_REQUIRED")
        self.assertEqual(self.client.request("DELETE", f"/admin/users/{user_id}",
                                             json={"confirm_email": "wrong@example.test"}).json()["detail"]["code"],
                         "DELETE_CONFIRMATION_REQUIRED")
        self.assertEqual(self.client.get(f"/admin/users/{user_id}").status_code, 200)

        active_id, active_email = self._new_user(status="active")
        active_delete = self.client.request("DELETE", f"/admin/users/{active_id}", json={"confirm_email": active_email})
        self.assertEqual(active_delete.status_code, 409, active_delete.text)
        self.assertEqual(active_delete.json()["detail"]["code"], "USER_MUST_BE_DISABLED_FIRST")
        self.assertEqual(self.client.get(f"/admin/users/{active_id}").status_code, 200)

        role_id = self._new_role()
        personal_role_name = f"Task 6 personal {uuid4().hex}"
        conn = default_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT name FROM roles WHERE role_id=%s", (role_id,))
                assigned_role_name = cur.fetchone()["name"]
                cur.execute("SELECT building_code FROM buildings WHERE building_code IS NOT NULL ORDER BY building_id LIMIT 1")
                building_code = cur.fetchone()["building_code"]
                cur.execute("SELECT permission_code FROM permissions WHERE permission_code='dashboard.view'")
                self.assertIsNotNone(cur.fetchone())
                cur.execute("INSERT INTO role_permissions(role_id,permission_code) VALUES (%s,'dashboard.view')",
                            (role_id,))
                cur.execute("INSERT INTO user_roles(user_id,role_id) VALUES (%s,%s)", (user_id, role_id))
                cur.execute("""INSERT INTO roles(name,description,is_system,created_by,personal_user_id)
                               VALUES (%s,'Personal test access',false,%s,%s) RETURNING role_id""",
                            (personal_role_name, self.admin_id, user_id))
                personal_role_id = cur.fetchone()["role_id"]
                cur.execute("INSERT INTO user_roles(user_id,role_id) VALUES (%s,%s)", (user_id, personal_role_id))
                cur.execute("INSERT INTO role_permissions(role_id,permission_code) VALUES (%s,'dashboard.view')",
                            (personal_role_id,))
                cur.execute("""INSERT INTO role_scopes(role_id,building_id,system_type_code)
                               SELECT %s,building_id,'HVAC' FROM buildings WHERE building_code=%s""",
                            (personal_role_id, building_code))
                cur.execute("""INSERT INTO dashboard_layouts(user_id,layout_json,created_by)
                               VALUES (%s,'{"widgets":["alerts"]}'::jsonb,%s)""", (user_id, self.admin_id))
                cur.execute("""INSERT INTO dashboard_layouts(role_id,layout_json,created_by)
                               VALUES (%s,'{"widgets":["health"]}'::jsonb,%s)""", (personal_role_id, self.admin_id))
                account_tokens.issue(cur, user_id=user_id, purpose="password_reset", created_by=self.admin_id)
                account_tokens.issue(cur, user_id=user_id, purpose="invite", created_by=self.admin_id)
                session_hash = auth_service.hash_token(secrets.token_urlsafe(32))
                cur.execute("""INSERT INTO user_sessions(user_id,token_hash,expires_at)
                               VALUES (%s,%s,now()+interval '1 hour')""", (user_id, session_hash))
                cur.execute("""INSERT INTO audit_log(actor_user_id,actor_email,action,target_type,target_id,detail)
                               VALUES (%s,%s,'test.before_delete','user',%s,'{}'::jsonb)""",
                            (self.admin_id, self.admin_email, str(user_id)))
            conn.commit()
        finally:
            conn.close()

        self.assertEqual(self.client.post(f"/admin/users/{user_id}/disable").status_code, 200)
        deleted = self.client.request("DELETE", f"/admin/users/{user_id}", json={"confirm_email": f" {email.upper()} "})
        self.assertEqual(deleted.status_code, 200, deleted.text)
        removed = deleted.json()["removed"]
        self.assertEqual(removed, {"sessions": 1, "tokens": 2, "layouts": 2, "role_assignments": 2,
                                   "dashboards": 0, "dashboards_shared": 0, "dashboard_shares": 0,
                                   "personal_access": {"roles": 1, "permissions": 1, "scopes": 1}})
        conn = default_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT count(*) AS n FROM users WHERE user_id=%s", (user_id,))
                self.assertEqual(cur.fetchone()["n"], 0)
                cur.execute("SELECT action,detail FROM audit_log WHERE target_type='user' AND target_id=%s "
                            "AND action IN ('test.before_delete','user.deleted') ORDER BY audit_id", (str(user_id),))
                audit_rows = cur.fetchall()
                self.assertEqual([row["action"] for row in audit_rows], ["test.before_delete", "user.deleted"])
                self.assertEqual(audit_rows[-1]["detail"]["email"], email)
                self.assertEqual(audit_rows[-1]["detail"]["display_name"], "Task 6 API user")
                self.assertEqual(audit_rows[-1]["detail"]["previous_status"], "disabled")
                self.assertEqual(audit_rows[-1]["detail"]["role_names"],
                                 sorted([assigned_role_name, personal_role_name]))
                self.assertEqual(audit_rows[-1]["detail"]["removed"], removed)
        finally:
            conn.close()

    def test_scoped_user_manager_cannot_take_over_a_more_privileged_account(self):
        """A users.manage holder must not reset, re-invite or edit an account that outranks them."""
        conn = default_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT building_id FROM buildings WHERE building_code IS NOT NULL ORDER BY building_id LIMIT 1")
                building_id = cur.fetchone()["building_id"]
        finally:
            conn.close()
        # The actor is a user manager scoped to one building, like a delegated site manager.
        self.actor_permissions = frozenset({"users.manage"})
        self.actor_scopes = (rbac.Scope(building_id, None),)

        reset = self.client.post(f"/admin/users/{self.admin_id}/password-reset")
        self.assertEqual(reset.status_code, 403, reset.text)
        self.assertEqual(reset.json()["detail"]["code"], "USER_TARGET_PRIVILEGED")
        self.assertNotIn("url", reset.json())

        email_change = self.client.patch(f"/admin/users/{self.admin_id}", json={"email": "attacker@example.test"})
        self.assertEqual(email_change.status_code, 403, email_change.text)
        self.assertEqual(email_change.json()["detail"]["code"], "USER_TARGET_PRIVILEGED")

        conn = default_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT email FROM users WHERE user_id=%s", (self.admin_id,))
                self.assertEqual(cur.fetchone()["email"], self.admin_email)
                cur.execute("""SELECT count(*) AS n FROM account_tokens
                                WHERE user_id=%s AND purpose='password_reset'""", (self.admin_id,))
                self.assertEqual(cur.fetchone()["n"], 0)
        finally:
            conn.close()

        # A pending invitee holding the Administrator role cannot be re-invited by the scoped manager either.
        pending_id, _ = self._new_user()
        conn = default_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT role_id FROM roles WHERE name='Administrator'")
                cur.execute("INSERT INTO user_roles(user_id,role_id) VALUES (%s,%s)",
                            (pending_id, cur.fetchone()["role_id"]))
            conn.commit()
        finally:
            conn.close()
        resend = self.client.post(f"/admin/users/{pending_id}/invitation/resend")
        self.assertEqual(resend.status_code, 403, resend.text)
        self.assertEqual(resend.json()["detail"]["code"], "USER_TARGET_PRIVILEGED")

        # The same manager may still edit an account that holds nothing beyond their own access.
        plain_id, _ = self._new_user()
        renamed = self.client.patch(f"/admin/users/{plain_id}", json={"display_name": "Renamed by manager"})
        self.assertEqual(renamed.status_code, 200, renamed.text)


    def test_non_admin_cannot_disable_enable_or_delete_users(self):
        user_id, email = self._new_user()
        self.actor_permissions = frozenset()
        responses = [
            self.client.patch(f"/admin/users/{user_id}", json={"status": "disabled"}),
            self.client.post(f"/admin/users/{user_id}/disable"),
            self.client.post(f"/admin/users/{user_id}/enable"),
            self.client.request("DELETE", f"/admin/users/{user_id}", json={"confirm_email": email}),
        ]
        self.assertEqual([response.status_code for response in responses], [403, 403, 403, 403])
        self.assertTrue(all(response.json()["detail"]["code"] == "AUTH_FORBIDDEN" for response in responses))
        self.actor_permissions = frozenset({"*"})
        self.assertEqual(self.client.get(f"/admin/users/{user_id}").json()["status"], "pending")
