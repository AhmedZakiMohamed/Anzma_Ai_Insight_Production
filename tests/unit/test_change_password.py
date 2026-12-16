"""POST /auth/change-password over the real Identity box and a scripted in-memory connection (no database).

Pins: the current password is checked with the login hashing and feeds the SAME failure counter and lock as login; the new password
meets the shared policy and differs; on success the hash is stored, every OTHER session is revoked (the current one kept) and
``auth.password_changed`` is audited without secrets; no response, audit row or log line carries a password."""
import json
import logging
import unittest

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app.api import auth_api
from app.boxes.identity.api import Principal, identity_box
from app.boxes.identity.errors import AuthBackendUnavailable
from app.boxes.identity.impl import auth_service as svc, rbac
from app.boxes.identity.impl.passwords import verify_password
from app.boxes.identity.impl.rate_limit import InMemoryTokenBucket, RateLimitSettings
from tests.unit.auth_fakes import FakeConnection, FakeCursor, make_user

OLD = "correct horse battery"
NEW = "a brand new passphrase 42"
WRONG = "wrong password here!!"


class Factory:
    def __init__(self, cursor, down=False):
        self.cursor, self.down, self.conns = cursor, down, []

    def __call__(self):
        if self.down:
            raise AuthBackendUnavailable("down")
        conn = FakeConnection(self.cursor)
        self.conns.append(conn)
        return conn


class ChangePasswordTests(unittest.TestCase):
    def setUp(self):
        self.cur = FakeCursor([make_user(password=OLD)])
        self.current_sid = self.cur.add_session("c" * 43)
        self.other_sid = self.cur.add_session("o" * 43)
        self.other_user_sid = None
        self.factory = Factory(self.cur)
        self.principal = Principal("user", 1, "ops@example.com", "Ops User", self.current_sid)
        self.client = self.client_with(InMemoryTokenBucket(RateLimitSettings(6000, 1000)))

    def client_with(self, limiter, principal="default"):
        box = identity_box(False, None, login_limiter=limiter, connect=self.factory)
        app = FastAPI()
        who = self.principal if principal == "default" else principal

        @app.middleware("http")
        async def signed_in(request: Request, call_next):   # what auth_middleware does for a resolved session
            request.state.principal = who
            return await call_next(request)

        app.include_router(auth_api.create_router(box))
        return TestClient(app)

    def post(self, current=OLD, new=NEW, **kw):
        return self.client.post("/auth/change-password", json={"current_password": current, "new_password": new}, **kw)

    def code(self, r):
        return r.status_code, r.json()["detail"]["code"]

    # ---- success ----
    def test_success_stores_a_new_hash_and_answers_changed(self):
        r = self.post()
        self.assertEqual((r.status_code, r.json()), (200, {"status": "changed"}))
        stored = self.cur.user()["password_hash"]
        self.assertTrue(verify_password(NEW, stored))
        self.assertFalse(verify_password(OLD, stored))
        self.assertEqual((self.factory.conns[0].commits, self.factory.conns[0].closed), (1, True))
        self.assertNotIn(NEW, r.text)

    def test_every_other_session_is_revoked_and_the_current_one_is_kept(self):
        third = self.cur.add_session("t" * 43)
        self.cur.add_session("x" * 43, user_id=2)  # another user's session is never touched
        self.cur.users[2] = make_user(user_id=2, email="other@example.com")
        self.cur.sessions[max(self.cur.sessions)]["user_id"] = 2
        self.assertEqual(self.post().status_code, 200)
        revoked = {sid for sid, row in self.cur.sessions.items() if row["revoked_at"] is not None}
        self.assertEqual(revoked, {self.other_sid, third})
        self.assertIsNone(self.cur.sessions[self.current_sid]["revoked_at"])

    def test_the_audit_row_has_no_secret_and_counts_the_revoked_sessions(self):
        self.post()
        rows = [a for a in self.cur.audit if a[0] == "auth.password_changed"]
        self.assertEqual(len(rows), 1)
        action, user_id, email, detail, ip = rows[0]
        self.assertEqual((user_id, email), (1, "ops@example.com"))
        self.assertEqual(json.loads(detail), {"other_sessions_revoked": 1})
        for secret in (OLD, NEW, self.cur.user()["password_hash"]):
            self.assertNotIn(secret, json.dumps(self.cur.audit, default=str))

    def test_success_clears_earlier_failures(self):
        self.cur.users[1].update(failed_login_count=3)
        self.assertEqual(self.post().status_code, 200)
        self.assertEqual(self.cur.user()["failed_login_count"], 0)

    # ---- wrong current password: same counter and lock as login ----
    def test_wrong_current_password_is_403_with_its_own_code_counted_and_committed(self):
        r = self.post(current=WRONG)
        self.assertEqual(self.code(r), (403, "AUTH_CURRENT_PASSWORD_INCORRECT"))
        self.assertEqual(r.json()["detail"]["message"], "Current password is incorrect.")
        self.assertEqual(self.cur.user()["failed_login_count"], 1)
        self.assertEqual(self.factory.conns[0].commits, 1)
        self.assertTrue(verify_password(OLD, self.cur.user()["password_hash"]))   # nothing changed
        self.assertEqual(self.cur.sessions[self.other_sid]["revoked_at"], None)
        for secret in (WRONG, NEW, OLD):
            self.assertNotIn(secret, r.text)
        self.assertIn("auth.password_change_failed", self.cur.actions())

    def test_a_wrong_current_password_never_reveals_whether_the_new_one_is_acceptable(self):
        short = self.post(current=WRONG, new="short")
        good = self.post(current=WRONG, new=NEW)
        self.assertEqual((short.status_code, short.json()), (good.status_code, good.json()))

    def test_five_failures_lock_the_account_with_retry_after_and_login_is_locked_too(self):
        for _ in range(4):
            self.assertEqual(self.post(current=WRONG).status_code, 403)
        r = self.post(current=WRONG)
        self.assertEqual(self.code(r), (429, "AUTH_ACCOUNT_LOCKED"))
        self.assertEqual(r.headers["retry-after"], "900")
        self.assertEqual(self.cur.user()["failed_login_count"], 5)
        self.assertIsNotNone(self.cur.user()["locked_until"])
        self.assertIn("auth.account_locked", self.cur.actions())
        self.assertEqual(self.code(self.post()), (429, "AUTH_ACCOUNT_LOCKED"))   # the right password is refused while locked
        # the shared lock: sign-in sees it as well
        login = self.client.post("/auth/login", json={"email": "ops@example.com", "password": OLD})
        self.assertEqual(login.status_code, 429)

    def test_failures_from_login_count_towards_the_change_lock(self):
        for _ in range(4):
            self.client.post("/auth/login", json={"email": "ops@example.com", "password": WRONG})
        r = self.post(current=WRONG)
        self.assertEqual(self.code(r), (429, "AUTH_ACCOUNT_LOCKED"))

    # ---- policy ----
    def test_a_short_new_password_is_422_with_the_existing_policy_code_and_nothing_changes(self):
        before = self.cur.user()["password_hash"]
        r = self.post(new="short")
        self.assertEqual(self.code(r), (422, "AUTH_PASSWORD_POLICY"))
        self.assertIn("at least 12 characters", r.json()["detail"]["message"])
        self.assertEqual(self.cur.user()["password_hash"], before)
        self.assertIsNone(self.cur.sessions[self.other_sid]["revoked_at"])
        self.assertNotIn("auth.password_changed", self.cur.actions())
        self.assertNotIn("short", r.text.replace("shortly", ""))

    def test_the_new_password_may_not_equal_the_email_or_be_missing_or_not_a_string(self):
        for new in ("ops@example.com", None, 12345678901234, "   ", ["a" * 20]):
            with self.subTest(new=new):
                r = self.post(new=new)
                self.assertEqual(self.code(r), (422, "AUTH_PASSWORD_POLICY"))
        self.assertTrue(verify_password(OLD, self.cur.user()["password_hash"]))

    def test_the_same_password_is_refused_with_the_policy_code(self):
        r = self.post(current=OLD, new=OLD)
        self.assertEqual(self.code(r), (422, "AUTH_PASSWORD_POLICY"))
        self.assertIn("different from the current", r.json()["detail"]["message"])
        self.assertNotIn(OLD, r.text)
        self.assertNotIn("auth.password_changed", self.cur.actions())

    def test_a_policy_failure_after_a_correct_current_password_is_not_a_failed_attempt(self):
        self.cur.users[1].update(failed_login_count=2)
        self.post(new="short")
        self.assertEqual(self.cur.user()["failed_login_count"], 0)

    # ---- who may call, rate limit, bad input ----
    def test_no_signed_in_user_is_403_and_touches_nothing(self):
        for who in (None, Principal("service")):
            with self.subTest(who=who):
                r = self.client_with(InMemoryTokenBucket(RateLimitSettings(6000, 1000)), principal=who).post(
                    "/auth/change-password", json={"current_password": OLD, "new_password": NEW})
                self.assertEqual(self.code(r), (403, "AUTH_FORBIDDEN"))
        self.assertEqual(self.factory.conns, [])

    def test_the_login_rate_limit_answers_429_before_the_database(self):
        self.client = self.client_with(InMemoryTokenBucket(RateLimitSettings(60, 1)))
        self.assertEqual(self.post().status_code, 200)
        opened = len(self.factory.conns)
        r = self.post(current=NEW, new=OLD + "2")
        self.assertEqual(self.code(r), (429, "AUTH_RATE_LIMITED"))
        self.assertIn("retry-after", r.headers)
        self.assertEqual(len(self.factory.conns), opened)

    def test_malformed_oversized_and_non_object_bodies_are_refused_without_echo(self):
        r = self.client.post("/auth/change-password", content=b"{not json", headers={"content-type": "application/json"})
        self.assertEqual(self.code(r), (400, "AUTH_REQUEST_INVALID"))
        r = self.client.post("/auth/change-password", json=["a", "b"])
        self.assertEqual(self.code(r), (400, "AUTH_REQUEST_INVALID"))
        r = self.client.post("/auth/change-password", json={"current_password": "x" * 9000, "new_password": NEW})
        self.assertEqual(self.code(r), (413, "AUTH_REQUEST_TOO_LARGE"))
        r = self.client.post("/auth/change-password", json={})
        self.assertEqual(r.status_code, 403)   # missing current password = a wrong one
        self.assertEqual(self.code(r), (403, "AUTH_CURRENT_PASSWORD_INCORRECT"))

    def test_an_account_without_a_local_password_is_refused_and_not_counted(self):
        self.cur.users[1].update(auth_provider="sso", password_hash=None)
        r = self.post()
        self.assertEqual(self.code(r), (403, "AUTH_PASSWORD_NOT_LOCAL"))
        self.assertEqual(self.cur.user()["failed_login_count"], 0)

    def test_database_outage_is_503_not_401(self):
        self.factory.down = True
        r = self.post()
        self.assertEqual(self.code(r), (503, "AUTH_UNAVAILABLE"))

    def test_no_password_reaches_the_logs(self):
        with self.assertLogs(level=logging.DEBUG) as logs:
            logging.getLogger("anzma.auth").debug("probe")
            self.post(current=WRONG)
            self.post()
        text = "\n".join(logs.output)
        for secret in (OLD, NEW, WRONG):
            self.assertNotIn(secret, text)


class RoutePolicyTests(unittest.TestCase):
    def test_change_password_needs_sign_in_but_no_permission(self):
        self.assertIsNone(rbac.route_permission("POST", "/auth/change-password"))
        nobody = rbac.Authorization(1, "n@example.test", frozenset(), ())
        self.assertIsNone(rbac.permission_denial(nobody, "POST", "/auth/change-password"))
        self.assertIs(rbac.route_permission("GET", "/auth/change-password"), rbac.UNMAPPED)

    def test_it_is_not_a_public_path(self):
        from app.api.auth_middleware import PUBLIC_PATHS
        self.assertNotIn("/auth/change-password", PUBLIC_PATHS)


if __name__ == "__main__":
    unittest.main()
