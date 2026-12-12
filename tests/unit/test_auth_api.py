"""HTTP-level tests for POST /auth/login, GET /auth/me and IdentityAPI.revoke_session (no real database)."""
import unittest
from datetime import timedelta
import os
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import auth_api
from app.boxes.identity.api import identity_box
from app.boxes.identity.impl import auth_service as svc
from app.boxes.identity.errors import AuthBackendUnavailable
from app.boxes.identity.impl.rate_limit import InMemoryTokenBucket, RateLimitSettings
from tests.unit.auth_fakes import NOW, FakeConnection, FakeCursor, make_user

GOOD = "correct horse battery"
BAD = "wrong password here"


class Factory:
    def __init__(self, cursor, down=False):
        self.cursor, self.down, self.conn = cursor, down, None

    def __call__(self):
        if self.down:
            raise AuthBackendUnavailable("down")
        self.conn = FakeConnection(self.cursor)
        return self.conn


class LoginApiTests(unittest.TestCase):
    def setUp(self):
        self.cur = FakeCursor([make_user()])
        self.factory = Factory(self.cur)
        self.client = self.client_with(InMemoryTokenBucket(RateLimitSettings(6000, 1000)))

    def client_with(self, limiter):
        """The router over the real Identity box with this limiter and this scripted connection (injected, nothing patched)."""
        app = FastAPI()
        app.include_router(auth_api.create_router(identity_box(False, None, login_limiter=limiter, connect=self.factory)))
        return TestClient(app)

    def post(self, email="ops@example.com", password=GOOD):
        return self.client.post("/auth/login", json={"email": email, "password": password})

    def test_success_sets_an_httponly_strict_cookie_and_returns_the_user(self):
        r = self.post()
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["user"]["email"], "ops@example.com")
        cookie = r.headers["set-cookie"].lower()
        self.assertIn("anzma_session=", cookie)
        self.assertIn("httponly", cookie)
        self.assertIn("samesite=strict", cookie)
        token = r.cookies.get("anzma_session")
        self.assertEqual(len(token), svc.SESSION_TOKEN_LENGTH)
        self.assertEqual(len(self.cur.sessions), 1)
        self.assertEqual((self.factory.conn.commits, self.factory.conn.closed), (1, True))

    def test_wrong_password_is_a_generic_401_without_a_cookie_and_the_failure_is_committed(self):
        r = self.post(password=BAD)
        self.assertEqual(r.status_code, 401)
        self.assertEqual(r.json()["detail"]["code"], "AUTH_INVALID_CREDENTIALS")
        self.assertNotIn("set-cookie", r.headers)
        self.assertNotIn(BAD, r.text)
        self.assertEqual(self.cur.user()["failed_login_count"], 1)
        self.assertEqual(self.factory.conn.commits, 1)

    def test_pending_disabled_and_expired_accounts_get_403_with_their_own_code(self):
        for status, expires, code in (("pending", None, "AUTH_ACCOUNT_PENDING"),
                                      ("disabled", None, "AUTH_ACCOUNT_DISABLED"),
                                      ("active", svc.utcnow() - timedelta(minutes=1), "AUTH_ACCOUNT_EXPIRED")):
            with self.subTest(code=code):
                self.cur.users[1].update(status=status, expires_at=expires, failed_login_count=0, locked_until=None)
                r = self.post()
                self.assertEqual((r.status_code, r.json()["detail"]["code"]), (403, code))
                self.assertNotIn("set-cookie", r.headers)
        self.assertEqual(self.cur.sessions, {})

    def test_five_failures_lock_the_account_with_retry_after(self):
        for _ in range(4):
            self.assertEqual(self.post(password=BAD).status_code, 401)
        r = self.post(password=BAD)
        self.assertEqual((r.status_code, r.json()["detail"]["code"]), (429, "AUTH_ACCOUNT_LOCKED"))
        self.assertEqual(r.headers["retry-after"], "900")
        self.assertEqual(self.post().status_code, 429)  # the right password is refused while locked

    def test_the_per_address_rate_limit_answers_429_before_touching_the_database(self):
        self.client = self.client_with(InMemoryTokenBucket(RateLimitSettings(60, 1)))
        self.assertEqual(self.post().status_code, 200)
        opened = self.factory.conn
        r = self.post()
        self.assertEqual((r.status_code, r.json()["detail"]["code"]), (429, "AUTH_RATE_LIMITED"))
        self.assertIn("retry-after", r.headers)
        self.assertIs(self.factory.conn, opened)

    def test_login_and_account_link_limits_read_positive_environment_settings(self):
        with mock.patch.dict(os.environ, {
            "ANZMA_LOGIN_RATE_LIMIT_PER_MIN": "17", "ANZMA_LOGIN_RATE_LIMIT_BURST": "4",
            "ANZMA_ACCOUNT_LINK_RATE_LIMIT_PER_MIN": "9", "ANZMA_ACCOUNT_LINK_RATE_LIMIT_BURST": "3",
        }):
            box = identity_box(False, None)   # no limiter given: the box builds both from the Config box (env read at build)
            self.assertEqual(box._login_limiter.settings, RateLimitSettings(17, 4))
            self.assertEqual(box._account_link_limiter.settings, RateLimitSettings(9, 3))
        with mock.patch.dict(os.environ, {
            "ANZMA_ACCOUNT_LINK_RATE_LIMIT_PER_MIN": "0", "ANZMA_ACCOUNT_LINK_RATE_LIMIT_BURST": "invalid",
        }):
            self.assertEqual(identity_box(False, None)._account_link_limiter.settings, RateLimitSettings(10, 5))

    def test_the_container_builds_both_limiters_from_settings(self):
        from app.boxes.config.api import config_box
        from app.shell.container import build_container
        with mock.patch.dict(os.environ, {"ANZMA_LOGIN_RATE_LIMIT_PER_MIN": "17", "ANZMA_LOGIN_RATE_LIMIT_BURST": "4",
                                          "ANZMA_ACCOUNT_LINK_RATE_LIMIT_PER_MIN": "9", "ANZMA_ACCOUNT_LINK_RATE_LIMIT_BURST": "3"}):
            settings = config_box().load_settings()
        box = build_container(settings).identity
        self.assertEqual((box._login_limiter.settings, box._account_link_limiter.settings),
                         (RateLimitSettings(17, 4), RateLimitSettings(9, 3)))

    def test_database_outage_is_a_503_not_a_401(self):
        self.factory.down = True
        r = self.post()
        self.assertEqual((r.status_code, r.json()["detail"]["code"]), (503, "AUTH_UNAVAILABLE"))

    def test_odd_bodies_get_a_generic_401_and_never_echo_the_password(self):
        r = self.post(email=123, password=["x"])
        self.assertEqual((r.status_code, r.json()["detail"]["code"]), (401, "AUTH_INVALID_CREDENTIALS"))
        r = self.client.post("/auth/login", json={"password": GOOD})
        self.assertEqual(r.status_code, 401)
        self.assertNotIn(GOOD, r.text)

    def test_me_without_the_middleware_reports_anonymous(self):
        self.assertEqual(self.client.get("/auth/me").json(), {"kind": "anonymous", "auth_disabled": True})


class RevokeCookieSessionTests(unittest.TestCase):
    def test_revokes_a_live_session_and_commits(self):
        cur = FakeCursor([make_user()])
        cur.add_session("A" * 43)
        factory = Factory(cur)
        self.assertTrue(identity_box(False, None, connect=factory).revoke_session("A" * 43))
        self.assertEqual((factory.conn.commits, factory.conn.closed), (1, True))
        self.assertEqual(cur.actions(), ["auth.logout"])

    def test_junk_tokens_do_not_open_the_database_and_outages_do_not_raise(self):
        opened = mock.Mock()
        box = identity_box(False, None, connect=opened)
        self.assertFalse(box.revoke_session(None))
        self.assertFalse(box.revoke_session("short"))
        opened.assert_not_called()
        self.assertFalse(identity_box(False, None, connect=Factory(FakeCursor(), down=True)).revoke_session("A" * 43))


if __name__ == "__main__":
    unittest.main()
