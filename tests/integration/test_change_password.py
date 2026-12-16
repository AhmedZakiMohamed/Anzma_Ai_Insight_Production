"""POST /auth/change-password against a real PostgreSQL, through the real Identity box AND the real auth middleware.

Runs only where the integration conftest accepts the target (a disposable database: tests/integration/pg_guard.py); the run is
refused otherwise. It creates its own users (``cpw-user-*@example.test``, no roles: the route needs only a signed-in user) and removes
them afterwards. Sessions are real rows of ``user_sessions`` created by POST /auth/login and used as bearer tokens.
Covers: success, other sessions revoked and the current one kept, wrong current password counted and locked like login, policy and
same-password refusals, the audit rows (no secret), and the route policy (no permission needed)."""
import json
import unittest
from http.cookies import SimpleCookie
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import auth_api, auth_middleware
from app.boxes.identity.api import identity_box
from app.boxes.identity.impl.passwords import hash_password
from app.boxes.identity.impl.rate_limit import InMemoryTokenBucket, RateLimitSettings
from app.boxes.identity.impl.security import default_connection

OLD = "integration old passphrase 1"
NEW = "integration new passphrase 2"
WRONG = "integration wrong passphrase"
EMAIL_LIKE = "cpw-user-%@example.test"


class ChangePasswordPostgresTests(unittest.TestCase):
    def setUp(self):
        self.identity = identity_box(False, None, login_limiter=InMemoryTokenBucket(RateLimitSettings(60000, 10000)))
        app = FastAPI()
        app.middleware("http")(auth_middleware.create_middleware(self.identity))
        app.include_router(auth_api.create_router(self.identity))
        self.client = TestClient(app)
        self.addCleanup(self._cleanup)
        self.email = f"cpw-user-{uuid4().hex}@example.test"
        self.user_id = self._new_user(self.email, OLD)

    # ---- helpers ----
    def _query(self, sql, params=()):
        conn = default_connection()
        try:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                rows = cur.fetchall() if cur.description else []
            conn.commit()
            return rows
        finally:
            conn.close()

    def _new_user(self, email, password):
        rows = self._query("""INSERT INTO users(email,display_name,password_hash,auth_provider,status)
                              VALUES (%s,'Change password test',%s,'local','active') RETURNING user_id""",
                           (email, hash_password(password)))
        return rows[0]["user_id"]

    def _cleanup(self):
        self._query("DELETE FROM users WHERE email LIKE %s", (EMAIL_LIKE,))

    def _login(self, password=OLD, email=None):
        r = self.client.post("/auth/login", json={"email": email or self.email, "password": password})
        return r

    def _token(self):
        r = self._login()
        self.assertEqual(r.status_code, 200, r.text)
        cookie = SimpleCookie()
        cookie.load(r.headers["set-cookie"])
        return cookie["anzma_session"].value

    def _post(self, token, current=OLD, new=NEW):
        return self.client.post("/auth/change-password", headers={"Authorization": f"Bearer {token}"},
                                json={"current_password": current, "new_password": new})

    def _me(self, token):
        return self.client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})

    def _user_row(self):
        return self._query("SELECT password_hash, failed_login_count, locked_until FROM users WHERE user_id=%s", (self.user_id,))[0]

    def _audit(self, action):
        return self._query("SELECT detail, source_ip, actor_user_id FROM audit_log WHERE action=%s AND target_id=%s",
                           (action, str(self.user_id)))

    # ---- tests ----
    def test_success_changes_the_password_and_signs_out_only_the_other_sessions(self):
        current, other = self._token(), self._token()
        self.assertEqual(self._me(other).status_code, 200)
        r = self._post(current)
        self.assertEqual((r.status_code, r.json()), (200, {"status": "changed"}), r.text)
        self.assertEqual(self._me(current).status_code, 200)            # the session that changed it stays
        self.assertEqual(self._me(other).status_code, 401)              # every other one is gone
        self.assertEqual(self._login(OLD).status_code, 401)
        self.assertEqual(self._login(NEW).status_code, 200)
        row = self._user_row()
        self.assertNotIn(NEW, row["password_hash"])
        self.assertEqual(row["failed_login_count"], 0)

    def test_the_audit_row_is_written_without_a_secret(self):
        current, _other = self._token(), self._token()
        self.assertEqual(self._post(current).status_code, 200)
        rows = self._audit("auth.password_changed")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["actor_user_id"], self.user_id)
        self.assertEqual(rows[0]["detail"], {"other_sessions_revoked": 1})
        dump = json.dumps(self._query("SELECT * FROM audit_log WHERE target_id=%s", (str(self.user_id),)), default=str)
        for secret in (OLD, NEW, WRONG, self._user_row()["password_hash"]):
            self.assertNotIn(secret, dump)

    def test_wrong_current_password_is_403_counted_and_changes_nothing(self):
        token = self._token()
        before = self._user_row()["password_hash"]
        r = self._post(token, current=WRONG)
        self.assertEqual((r.status_code, r.json()["detail"]["code"]), (403, "AUTH_CURRENT_PASSWORD_INCORRECT"), r.text)
        self.assertEqual(self._user_row()["failed_login_count"], 1)
        self.assertEqual(self._user_row()["password_hash"], before)
        self.assertEqual(self._me(token).status_code, 200)
        self.assertEqual(len(self._audit("auth.password_change_failed")), 1)
        self.assertEqual(self._audit("auth.password_changed"), [])

    def test_failures_lock_the_account_like_login_does(self):
        token = self._token()
        for _ in range(4):
            self.assertEqual(self._post(token, current=WRONG).status_code, 403)
        r = self._post(token, current=WRONG)
        self.assertEqual((r.status_code, r.json()["detail"]["code"]), (429, "AUTH_ACCOUNT_LOCKED"), r.text)
        self.assertIn("retry-after", r.headers)
        self.assertIsNotNone(self._user_row()["locked_until"])
        self.assertEqual(self._post(token).status_code, 429)             # the right current password is refused while locked
        self.assertEqual(self._login(OLD).status_code, 429)              # and so is sign-in: one shared lock
        self.assertEqual(len(self._audit("auth.account_locked")), 1)

    def test_policy_and_same_password_are_422_with_the_existing_code(self):
        token = self._token()
        for new in ("short", OLD, self.email):
            with self.subTest(new=new):
                r = self._post(token, new=new)
                self.assertEqual((r.status_code, r.json()["detail"]["code"]), (422, "AUTH_PASSWORD_POLICY"), r.text)
                self.assertNotIn(OLD, r.text)
        self.assertEqual(self._login(OLD).status_code, 200)              # nothing changed
        self.assertEqual(self._audit("auth.password_changed"), [])

    def test_it_needs_a_signed_in_user_and_no_permission(self):
        anonymous = self.client.post("/auth/change-password", json={"current_password": OLD, "new_password": NEW})
        self.assertEqual(anonymous.status_code, 401)                      # no credential: the middleware answers
        self.assertEqual(self._post(self._token()).status_code, 200)      # a user with no role at all may change their own password


if __name__ == "__main__":
    unittest.main()
