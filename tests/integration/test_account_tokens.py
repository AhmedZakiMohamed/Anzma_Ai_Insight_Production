"""Real PostgreSQL exercise for account invitation/reset lifecycle.

Enabled only in the explicitly named disposable `anzma_account_tokens_test` database
with PGHOST=db. It refuses to run against any other target.
"""
import os
import secrets
import unittest
from uuid import uuid4
from unittest import mock

import psycopg2

from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.testclient import TestClient

from app.api import auth_api
from app.boxes.identity.api import identity_box
from app.boxes.identity.impl import auth_service, rbac
from app.boxes.identity.impl.passwords import hash_password
from app.boxes.identity.impl.security import default_connection
from app.boxes.identity.impl.email_service import EmailService
from app.boxes.identity.impl.rate_limit import InMemoryTokenBucket, RateLimitSettings


ENABLED = (os.getenv("ANZMA_ACCOUNT_TOKENS_TESTS") == "1" and
           os.getenv("PGDATABASE") == "anzma_account_tokens_test" and
           os.getenv("PGHOST") == "db")


class CapturingEmailTransport:
    def __init__(self, fail=False):
        self.messages = []
        self.fail = fail

    def send(self, message, settings):
        if self.fail:
            raise RuntimeError("fake SMTP rejection")
        self.messages.append(message)


@unittest.skipUnless(ENABLED, "requires isolated PostgreSQL: PGHOST=db, PGDATABASE=anzma_account_tokens_test")
class AccountTokenPostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        conn = default_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT current_database() AS db, inet_server_port() AS port")
                identity = cur.fetchone()
                if identity["db"] != "anzma_account_tokens_test":
                    raise AssertionError(f"Unsafe integration database: {identity}")
                cur.execute("SELECT role_id FROM roles WHERE name='Administrator'")
                row = cur.fetchone()
                if row is None:
                    raise AssertionError("Administrator role is not seeded")
                cls.admin_role_id = row["role_id"]
                cur.execute("SELECT permission_code FROM permissions")
                cls.all_permissions = frozenset(row["permission_code"] for row in cur.fetchall())
                cur.execute("SELECT role_id FROM roles WHERE name='Security'")
                cls.security_role_id = cur.fetchone()["role_id"]
                cls.admin_email = "task7-account-token-admin@example.test"
                cur.execute("SELECT user_id FROM users WHERE email=%s", (cls.admin_email,))
                existing = cur.fetchone()
                if existing:
                    cls.admin_id = existing["user_id"]
                else:
                    cur.execute("""INSERT INTO users(email,display_name,password_hash,auth_provider,status)
                                   VALUES (%s,'Task 7 test administrator',%s,'local','active') RETURNING user_id""",
                                (cls.admin_email, hash_password("admin passphrase 2026")))
                    cls.admin_id = cur.fetchone()["user_id"]
                cur.execute("INSERT INTO user_roles(user_id,role_id) VALUES (%s,%s) ON CONFLICT DO NOTHING",
                            (cls.admin_id, cls.admin_role_id))
            conn.commit()
        finally:
            conn.close()

    def setUp(self):
        self.admin_email = self.__class__.admin_email
        self.admin_id = self.__class__.admin_id
        self.actor_permissions = frozenset({"*"})
        self.actor_scopes = (rbac.Scope(None, None),)
        self.email_transport = CapturingEmailTransport()
        mailer = EmailService(self.email_transport)
        mail_env = mock.patch.dict(os.environ, {
            "MAIL_PROVIDER": "smtp", "MAIL_HOST": "smtp.example.test", "MAIL_PORT": "587",
            "MAIL_USERNAME": "test-user", "MAIL_PASSWORD": "test-password", "MAIL_SECURITY": "starttls",
            "MAIL_FROM_EMAIL": "noreply@example.test", "MAIL_FROM_NAME": "Anzma",
            "MAIL_TIMEOUT_SECONDS": "15", "FRONTEND_URL": "https://app.example.test",
            "ANZMA_ENVIRONMENT": "production", "ANZMA_PASSWORD_RESET_TOKEN_MINUTES": "30",
        })
        mail_env.start()
        self.addCleanup(mail_env.stop)
        self.app = FastAPI()

        @self.app.middleware("http")
        async def attach_test_actor(request: Request, call_next):
            if request.url.path.startswith("/admin/"):
                request.state.principal = auth_service.Principal("user", self.admin_id, self.admin_email)
                request.state.authorization = rbac.Authorization(
                    self.admin_id, self.admin_email, self.actor_permissions, self.actor_scopes)
            return await call_next(request)

        # The router runs over the real Identity box with this mailer and a generous account-link limiter (injected, nothing patched);
        # tests that need another limiter swap ``self.identity._account_link_limiter`` for the length of a ``with``.
        self.identity = identity_box(False, None, account_link_limiter=InMemoryTokenBucket(RateLimitSettings(60000, 1000)), mailer=mailer)
        self.app.include_router(auth_api.create_router(self.identity))
        self.app.mount("/static", StaticFiles(directory="app/dashboard/static"), name="static")
        self.client = TestClient(self.app)
        self.addCleanup(self._cleanup)

    def _new_user(self, email, status="pending", password_hash_value=None):
        conn = default_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("""INSERT INTO users(email,display_name,password_hash,auth_provider,status)
                               VALUES (%s,'Task 7 test user',%s,'local',%s) RETURNING user_id""",
                            (email, password_hash_value, status))
                user_id = cur.fetchone()["user_id"]
            conn.commit()
        finally:
            conn.close()
        return user_id

    def _cleanup(self):
        conn = default_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM users WHERE email LIKE 'task7-user-%@example.test'")
            conn.commit()
        finally:
            conn.close()

    def _invite(self):
        email = f"task7-user-{uuid4().hex}@example.test"
        response = self.client.post("/admin/users/invitations", json={
            "email": email, "display_name": "Invited Security User", "roles": ["Security"]})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["status"], "pending")
        url = response.json()["invite_url"]
        self.assertTrue(url.startswith("/accept-invite#token="))
        self.assertEqual(response.json()["email_status"], "sent")
        self.assertEqual(self.email_transport.messages[-1]["To"], email)
        self.assertIn("https://app.example.test/accept-invitation#token=",
                      self.email_transport.messages[-1].get_body(preferencelist=("plain",)).get_content())
        return email, response.json(), url.rsplit("=", 1)[1]

    def test_forgot_password_is_generic_and_emails_only_an_eligible_local_user(self):
        email = f"task7-user-{uuid4().hex}@example.test"
        user_id = self._new_user(email, "active", hash_password("original password 2026"))
        previous_login = self.client.post("/auth/login", json={
            "email": email, "password": "original password 2026"})
        self.assertEqual(previous_login.status_code, 200, previous_login.text)
        previous_session = previous_login.cookies["anzma_session"]
        unknown = self.client.post("/auth/forgot-password", json={"email": "missing@example.test"})
        known = self.client.post("/auth/forgot-password", json={"email": email})
        self.assertEqual((unknown.status_code, unknown.json()), (202, known.json()))
        self.assertEqual(len(self.email_transport.messages), 1)
        message = self.email_transport.messages[0]
        self.assertEqual(message["To"], email)
        plain = message.get_body(preferencelist=("plain",)).get_content()
        token = plain.split("#token=", 1)[1].split()[0]
        self.assertIn("https://app.example.test/reset-password#token=", plain)

        conn = default_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT token_hash,expires_at-created_at AS lifetime,created_by FROM account_tokens WHERE user_id=%s AND purpose='password_reset'",
                            (user_id,))
                token_row = cur.fetchone()
                sibling_raw = secrets.token_urlsafe(32)
                cur.execute("""INSERT INTO account_tokens(user_id,purpose,token_hash,expires_at,created_by)
                               VALUES (%s,'password_reset',%s,now()+interval '30 minutes',NULL)
                               RETURNING account_token_id""",
                            (user_id, auth_service.hash_token(sibling_raw)))
                sibling_id = cur.fetchone()["account_token_id"]
                cur.execute("SELECT action FROM audit_log WHERE target_id=%s", (str(user_id),))
                actions = [row["action"] for row in cur.fetchall()]
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(token_row["token_hash"], auth_service.hash_token(token))
        self.assertEqual(token_row["lifetime"].total_seconds(), 1800)
        self.assertIsNone(token_row["created_by"])
        self.assertIn("auth.password_reset_requested", actions)

        result = self.client.post("/auth/reset-password", json={
            "token": token, "password": "new secure password 2026"})
        self.assertEqual(result.status_code, 200, result.text)
        conn = default_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT revoked_at FROM user_sessions WHERE token_hash=%s",
                            (auth_service.hash_token(previous_session),))
                revoked_session = cur.fetchone()
                cur.execute("SELECT revoked_at FROM account_tokens WHERE account_token_id=%s", (sibling_id,))
                revoked_sibling = cur.fetchone()
        finally:
            conn.close()
        self.assertIsNotNone(revoked_session["revoked_at"])
        self.assertIsNotNone(revoked_sibling["revoked_at"])
        login = self.client.post("/auth/login", json={
            "email": email, "password": "new secure password 2026"})
        self.assertEqual(login.status_code, 200, login.text)

        self.client.post("/auth/forgot-password", json={"email": email})
        latest_plain = self.email_transport.messages[-1].get_body(preferencelist=("plain",)).get_content()
        expired_token = latest_plain.split("#token=", 1)[1].split()[0]
        conn = default_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("UPDATE account_tokens SET created_at=now()-interval '2 minutes', expires_at=now()-interval '1 minute' WHERE token_hash=%s",
                            (auth_service.hash_token(expired_token),))
            conn.commit()
        finally:
            conn.close()
        expired = self.client.post("/auth/reset-password", json={
            "token": expired_token, "password": "expired link password 2026"})
        self.assertEqual(expired.status_code, 400)

    def test_forgot_password_does_not_issue_tokens_for_pending_or_sso_accounts(self):
        pending = f"task7-user-{uuid4().hex}@example.test"
        sso = f"task7-user-{uuid4().hex}@example.test"
        disabled = f"task7-user-{uuid4().hex}@example.test"
        expired = f"task7-user-{uuid4().hex}@example.test"
        self._new_user(pending, "pending")
        self._new_user(disabled, "disabled", hash_password("disabled password 2026"))
        expired_id = self._new_user(expired, "active", hash_password("expired password 2026"))
        conn = default_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("""INSERT INTO users(email,display_name,password_hash,auth_provider,external_subject,status)
                               VALUES (%s,'SSO user',NULL,'oidc',%s,'active')""",
                            (sso, "sso-subject-" + uuid4().hex))
                cur.execute("UPDATE users SET expires_at=now()-interval '1 minute' WHERE user_id=%s", (expired_id,))
            conn.commit()
        finally:
            conn.close()
        before = len(self.email_transport.messages)
        generic = self.client.post("/auth/forgot-password", json={"email": "not-registered@example.test"})
        for address in (pending, disabled, expired, sso):
            response = self.client.post("/auth/forgot-password", json={"email": address})
            self.assertEqual((response.status_code, response.json()), (generic.status_code, generic.json()))
        self.assertEqual(len(self.email_transport.messages), before)

    def test_mail_failure_keeps_invitation_pending_and_retry_path_works(self):
        self.email_transport.fail = True
        email = f"task7-user-{uuid4().hex}@example.test"
        failed = self.client.post("/admin/users/invitations", json={
            "email": email, "display_name": "Mail failure user", "roles": ["Security"]})
        self.assertEqual((failed.status_code, failed.json()["detail"]["code"]),
                         (503, "ACCOUNT_EMAIL_DELIVERY_FAILED"))
        conn = default_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT user_id,status FROM users WHERE email=%s", (email,))
                user = cur.fetchone()
                cur.execute("SELECT count(*) AS n FROM account_tokens WHERE user_id=%s AND purpose='invite' AND revoked_at IS NULL",
                            (user["user_id"],))
                open_tokens = cur.fetchone()["n"]
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(user["status"], "pending")
        self.assertEqual(open_tokens, 1)
        self.email_transport.fail = False
        resent = self.client.post(f"/admin/users/{user['user_id']}/invitation/resend")
        self.assertEqual((resent.status_code, resent.json()["email_status"]), (200, "sent"))

    def test_invitation_scope_escalation_is_rejected(self):
        self.actor_permissions = self.__class__.all_permissions
        self.actor_scopes = (rbac.Scope(999999, "CCTV"),)
        # Security role's CCTV scope is building-unrestricted and exceeds this actor's site scope.
        email = f"task7-user-{uuid4().hex}@example.test"
        response = self.client.post("/admin/users/invitations", json={
            "email": email, "display_name": "Scoped role", "roles": ["Security"]})
        self.assertEqual((response.status_code, response.json()["detail"]["code"]),
                         (403, "ACCOUNT_ROLE_SCOPE_ESCALATION"))

    def test_invite_accept_replay_and_login(self):
        email, issued, token = self._invite()
        conn = default_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT user_id,password_hash,status FROM users WHERE email=%s", (email,))
                user = cur.fetchone()
                cur.execute("SELECT token_hash FROM account_tokens WHERE user_id=%s", (user["user_id"],))
                stored = cur.fetchone()["token_hash"]
                cur.execute("SELECT role_id FROM user_roles WHERE user_id=%s", (user["user_id"],))
                role = cur.fetchone()["role_id"]
        finally:
            conn.close()
        self.assertEqual((user["status"], user["password_hash"], role), ("pending", None, self.security_role_id))
        self.assertEqual(stored, auth_service.hash_token(token))
        self.assertNotEqual(stored, token)
        conn = default_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT action,detail::text AS detail FROM audit_log WHERE target_type='user' AND target_id=%s",
                            (str(user["user_id"]),))
                audit = cur.fetchall()
        finally:
            conn.close()
        audit_text = " ".join(item["detail"] for item in audit)
        self.assertIn("auth.invite_created", [item["action"] for item in audit])
        self.assertNotIn(token, audit_text)
        self.assertNotIn("security passphrase 2026", audit_text)
        accepted = self.client.post("/auth/accept-invite", json={"token": token, "password": "security passphrase 2026"})
        self.assertEqual(accepted.status_code, 200, accepted.text)
        replay = self.client.post("/auth/accept-invite", json={"token": token, "password": "security passphrase 2026"})
        self.assertEqual(replay.status_code, 400)
        login = self.client.post("/auth/login", json={"email": email, "password": "security passphrase 2026"})
        self.assertEqual(login.status_code, 200, login.text)
        self.assertEqual(login.json()["status"], "authenticated")
        conn = default_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT action FROM audit_log WHERE target_type='user' AND target_id=%s",
                            (str(user["user_id"]),))
                actions = [row["action"] for row in cur.fetchall()]
        finally:
            conn.close()
        self.assertIn("auth.invite_accepted", actions)

    def test_database_enforces_one_open_invite_per_user(self):
        _, invite, _ = self._invite()
        conn = default_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SAVEPOINT duplicate_open_invite")
                with self.assertRaises(psycopg2.errors.UniqueViolation):
                    cur.execute("""INSERT INTO account_tokens(user_id,purpose,token_hash,expires_at,created_by)
                                   VALUES (%s,'invite',%s,now()+interval '1 hour',%s)""",
                                (invite["user_id"], auth_service.hash_token("second digest probe"), self.admin_id))
                cur.execute("ROLLBACK TO SAVEPOINT duplicate_open_invite")
                cur.execute("RELEASE SAVEPOINT duplicate_open_invite")
            conn.commit()
        finally:
            conn.close()

    def test_public_token_page_and_rate_limit(self):
        self.assertEqual(self.client.get("/accept-invite").status_code, 200)
        self.assertEqual(self.client.get("/reset-password").status_code, 200)
        self.assertEqual(self.client.get("/static/account-token.js").status_code, 200)
        now = [100.0]
        limiter = InMemoryTokenBucket(RateLimitSettings(60, 1), clock=lambda: now[0])
        with mock.patch.object(self.identity, "_account_link_limiter", limiter):
            first = self.client.post("/auth/accept-invite", json={"token": "bad", "password": "not used"})
            second = self.client.post("/auth/accept-invite", json={"token": "bad", "password": "not used"})
            now[0] += 2
            third = self.client.post("/auth/accept-invite", json={"token": "bad", "password": "not used"})
        self.assertEqual(first.status_code, 400)
        self.assertEqual(second.status_code, 429)
        self.assertGreaterEqual(int(second.headers["retry-after"]), 1)
        self.assertEqual(third.status_code, 400)
        now = [200.0]
        limiter = InMemoryTokenBucket(RateLimitSettings(60, 1), clock=lambda: now[0])
        with mock.patch.object(self.identity, "_account_link_limiter", limiter):
            forgot_first = self.client.post("/auth/forgot-password", json={"email": "missing@example.test"})
            forgot_limited = self.client.post("/auth/forgot-password", json={"email": "missing@example.test"})
            now[0] += 2
            forgot_after_window = self.client.post("/auth/forgot-password", json={"email": "missing@example.test"})
        self.assertEqual(forgot_first.status_code, 202)
        self.assertEqual(forgot_limited.status_code, 429)
        self.assertGreaterEqual(int(forgot_limited.headers["retry-after"]), 1)
        self.assertEqual(forgot_after_window.status_code, 202)
        now = [300.0]
        limiter = InMemoryTokenBucket(RateLimitSettings(60, 1), clock=lambda: now[0])
        with mock.patch.object(self.identity, "_account_link_limiter", limiter):
            reset_first = self.client.post("/auth/reset-password", json={"token": "bad", "password": "ignored"})
            reset_limited = self.client.post("/auth/reset-password", json={"token": "bad", "password": "ignored"})
            now[0] += 2
            reset_after_window = self.client.post("/auth/reset-password", json={"token": "bad", "password": "ignored"})
        self.assertEqual(reset_first.status_code, 400)
        self.assertEqual(reset_limited.status_code, 429)
        self.assertGreaterEqual(int(reset_limited.headers["retry-after"]), 1)
        self.assertEqual(reset_after_window.status_code, 400)
        secret = "do-not-echo-token-or-password"
        with mock.patch.object(self.identity, "_account_link_limiter",
                               InMemoryTokenBucket(RateLimitSettings(60000, 1000))):
            malformed = self.client.post("/auth/accept-invite", content=f'["{secret}"]',
                                          headers={"Content-Type": "application/json"})
        self.assertEqual(malformed.status_code, 400)
        self.assertNotIn(secret, malformed.text)

    def test_revoked_and_expired_invite_links_are_rejected(self):
        _, invite, token = self._invite()
        user_id = invite["user_id"]
        resent = self.client.post(f"/admin/users/{user_id}/invitation/resend")
        self.assertEqual(resent.status_code, 200, resent.text)
        replacement = resent.json()["url"].rsplit("=", 1)[1]
        self.assertEqual(self.client.post("/auth/accept-invite", json={
            "token": token, "password": "security passphrase 2026"}).status_code, 400)
        self.assertEqual(self.client.post("/auth/accept-invite", json={
            "token": replacement, "password": "security passphrase 2026"}).status_code, 200)
        conn = default_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT action FROM audit_log WHERE target_type='user' AND target_id=%s", (str(user_id),))
                actions = [row["action"] for row in cur.fetchall()]
        finally:
            conn.close()
        self.assertIn("auth.invite_resent", actions)
        self.assertIn("auth.invite_accepted", actions)
        _, invite, token = self._invite()
        user_id = invite["user_id"]
        revoked = self.client.delete(f"/admin/users/{user_id}/invitation")
        self.assertEqual(revoked.status_code, 200)
        self.assertEqual(self.client.post("/auth/accept-invite", json={
            "token": token, "password": "security passphrase 2026"}).status_code, 400)
        conn = default_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT action FROM audit_log WHERE target_type='user' AND target_id=%s",
                            (str(user_id),))
                actions = [row["action"] for row in cur.fetchall()]
        finally:
            conn.close()
        self.assertIn("auth.invite_revoked", actions)
        _, invite, token = self._invite()
        conn = default_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("UPDATE account_tokens SET created_at=now()-interval '2 hours', expires_at=now()-interval '1 minute' WHERE user_id=%s",
                            (invite["user_id"],))
            conn.commit()
        finally:
            conn.close()
        expired = self.client.post("/auth/accept-invite", json={
            "token": token, "password": "security passphrase 2026"})
        self.assertEqual(expired.status_code, 400)

    def test_role_escalation_is_denied(self):
        self.actor_permissions = frozenset({"users.manage"})
        response = self.client.post("/admin/users/invitations", json={
            "email": f"task7-user-{uuid4().hex}@example.test", "display_name": "Escalation",
            "roles": ["Security"]})
        self.assertEqual((response.status_code, response.json()["detail"]["code"]),
                         (403, "ACCOUNT_ROLE_ESCALATION"))

    def test_active_email_cannot_be_invited_and_admin_reset_link_works(self):
        email = f"task7-user-{uuid4().hex}@example.test"
        user_id = self._new_user(email, "active", hash_password("original password 2026"))
        blocked = self.client.post("/admin/users/invitations", json={
            "email": email, "display_name": "Already active", "roles": ["Security"]})
        self.assertEqual((blocked.status_code, blocked.json()["detail"]["code"]),
                         (409, "ACCOUNT_ALREADY_ACTIVE"))
        issued = self.client.post(f"/admin/users/{user_id}/password-reset")
        self.assertEqual(issued.status_code, 200, issued.text)
        token = issued.json()["url"].rsplit("=", 1)[1]
        reset = self.client.post("/auth/reset-password", json={"token": token, "password": "replacement passphrase 2026"})
        self.assertEqual(reset.status_code, 200, reset.text)
        replay = self.client.post("/auth/reset-password", json={"token": token, "password": "replacement passphrase 2026"})
        self.assertEqual(replay.status_code, 400)
        login = self.client.post("/auth/login", json={"email": email, "password": "replacement passphrase 2026"})
        self.assertEqual(login.status_code, 200, login.text)
        self.assertNotIn(token, login.text)
        conn = default_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT action,detail::text AS detail FROM audit_log WHERE target_type='user' AND target_id=%s",
                            (str(user_id),))
                audit = cur.fetchall()
        finally:
            conn.close()
        self.assertIn("auth.password_reset_link_created", [row["action"] for row in audit])
        self.assertIn("auth.password_reset", [row["action"] for row in audit])
        self.assertNotIn(token, " ".join(row["detail"] for row in audit))


if __name__ == "__main__":
    unittest.main()
