import os
import unittest
from datetime import timedelta
from unittest import mock

from app.boxes.identity.impl import security
from app.boxes.identity.impl.security import (AuthBackendUnavailable, CompositeAuthenticator, EnvironmentBearerAuthenticator,
                          SERVICE_PRINCIPAL, SessionAuthenticator, resolve_principal, socket_authenticate,
                          socket_token_from_auth)
from tests.unit.auth_fakes import NOW, FakeConnection, FakeCursor, make_user

LEGACY = "L" * 40            # >= 32 characters, but not shaped like a session token (43 characters)
SESSION = "S" * 43


class Factory:
    """Counts how often the database is opened and can simulate an outage."""

    def __init__(self, cursor=None, down=False):
        self.cursor, self.down, self.opened = cursor or FakeCursor([make_user()]), down, 0

    def __call__(self):
        self.opened += 1
        if self.down:
            raise AuthBackendUnavailable("down")
        self.conn = FakeConnection(self.cursor)
        return self.conn


def build(factory):
    return CompositeAuthenticator(EnvironmentBearerAuthenticator(),
                                  SessionAuthenticator(connection_factory=factory, clock=lambda: NOW))


class AuthenticatorTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ, {"ANZMA_API_TOKEN": LEGACY}, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("ANZMA_LEGACY_TOKEN_ENABLED", None)

    def test_legacy_token_is_a_service_principal_and_never_opens_the_database(self):
        factory = Factory()
        auth = build(factory)
        self.assertIs(auth.authenticate(LEGACY), True)
        self.assertEqual(auth.resolve(LEGACY), SERVICE_PRINCIPAL)
        self.assertEqual(factory.opened, 0)

    def test_machine_token_is_limited_to_write_or_control_routes_and_not_socket_users(self):
        self.assertTrue(security.service_route_allowed("POST", "/events"))
        self.assertTrue(security.service_route_allowed("POST", "/alerts/run"))
        self.assertFalse(security.service_route_allowed("GET", "/alerts"))
        self.assertFalse(security.service_route_allowed("POST", "/chat"))
        with mock.patch.object(security, "authenticator", build(Factory())):
            self.assertFalse(socket_authenticate({"token": LEGACY}))

    def test_production_security_configuration_requires_secure_cookie_and_enabled_auth(self):
        base = {"ANZMA_ENVIRONMENT": "production", "ANZMA_API_TOKEN": LEGACY,
                "ANZMA_AUTH_DISABLED": "false", "ANZMA_COOKIE_SECURE": "true"}
        security.validate_security_configuration(base)
        for change, expected in (({"ANZMA_COOKIE_SECURE": "false"}, "ANZMA_COOKIE_SECURE"),
                                 ({"ANZMA_AUTH_DISABLED": "true"}, "ANZMA_AUTH_DISABLED"),
                                 ({"ANZMA_API_TOKEN": "short"}, "ANZMA_API_TOKEN")):
            with self.subTest(change=change), self.assertRaisesRegex(RuntimeError, expected):
                security.validate_security_configuration({**base, **change})

    def test_auth_disabled_is_refused_outside_an_explicit_local_environment(self):
        """Turning auth off needs ANZMA_ENVIRONMENT=local; the development default must not allow it (review finding H6)."""
        for environment in ({}, {"ANZMA_ENVIRONMENT": "development"}, {"ANZMA_ENVIRONMENT": "staging"},
                            {"ANZMA_ENVIRONMENT": "production"}):
            with self.subTest(environment=environment), self.assertRaisesRegex(RuntimeError, "ANZMA_AUTH_DISABLED"):
                security.validate_security_configuration({**environment, "ANZMA_AUTH_DISABLED": "true"})
        for value in ("local", " LOCAL "):
            with self.subTest(value=value):
                security.validate_security_configuration({"ANZMA_ENVIRONMENT": value, "ANZMA_AUTH_DISABLED": "true"})
        security.validate_security_configuration({"ANZMA_AUTH_DISABLED": "false"})

    def test_cookie_secure_spellings_accepted_at_startup_also_set_the_secure_flag(self):
        """Startup validation and the cookie code must agree on what counts as "on" (review finding H4)."""
        from fastapi.testclient import TestClient
        from app import main
        from app.boxes.identity.impl.auth_service import Principal
        base = {"ANZMA_ENVIRONMENT": "production", "ANZMA_API_TOKEN": LEGACY, "ANZMA_AUTH_DISABLED": "false"}
        user = Principal("user", 3, "user@example.test", "User", 9)
        for value in ("true", "1", "yes", "on", "TRUE", " true "):
            with self.subTest(value=value), mock.patch.dict(os.environ, {"ANZMA_COOKIE_SECURE": value}):
                security.validate_security_configuration({**base, "ANZMA_COOKIE_SECURE": value})
                self.assertTrue(main.container.identity.cookie_secure())
                with mock.patch.object(main.container.identity, "auth_disabled", False),                      mock.patch.object(main.container.identity, "resolve_principal", return_value=user):
                    response = TestClient(main.api).post("/auth/session", headers={"Authorization": "Bearer x"})
                self.assertEqual(response.status_code, 200, response.text)
                self.assertIn("secure", response.headers["set-cookie"].lower())
        for value in ("false", "0", "no", "off", ""):
            with self.subTest(value=value), mock.patch.dict(os.environ, {"ANZMA_COOKIE_SECURE": value}):
                self.assertFalse(main.container.identity.cookie_secure())

    def test_junk_credentials_are_false_and_never_open_the_database(self):
        factory = Factory()
        auth = build(factory)
        for junk in (None, "", "short", "x" * 100):
            self.assertIs(auth.authenticate(junk), False)
        self.assertEqual(factory.opened, 0)

    def test_a_live_session_resolves_to_the_user_and_commits_and_closes(self):
        cur = FakeCursor([make_user()])
        cur.add_session(SESSION, last_seen=NOW - timedelta(minutes=5))
        factory = Factory(cur)
        auth = build(factory)
        principal = auth.resolve(SESSION)
        self.assertEqual((principal.kind, principal.email), ("user", "ops@example.com"))
        self.assertEqual((factory.conn.commits, factory.conn.closed), (1, True))
        self.assertIs(auth.authenticate(SESSION), True)

    def test_an_unknown_well_formed_token_is_false(self):
        factory = Factory()
        self.assertIs(build(factory).authenticate("Z" * 43), False)
        self.assertEqual(factory.opened, 1)

    def test_a_disabled_user_is_false_even_with_a_live_session_row(self):
        cur = FakeCursor([make_user(status="disabled")])
        cur.add_session(SESSION)
        self.assertIs(build(Factory(cur)).authenticate(SESSION), False)

    def test_database_outage_is_reported_as_unavailable_not_as_invalid(self):
        auth = build(Factory(down=True))
        with self.assertRaises(AuthBackendUnavailable):
            auth.authenticate(SESSION)
        self.assertIs(auth.authenticate(LEGACY), True)  # the legacy secret still works while the database is down

    def test_retiring_the_legacy_token_rejects_it(self):
        os.environ["ANZMA_LEGACY_TOKEN_ENABLED"] = "false"
        self.assertIs(build(Factory()).authenticate(LEGACY), False)

    def test_resolve_principal_wraps_authenticators_that_only_have_authenticate(self):
        class Bare:
            def authenticate(self, token):
                return token == "ok"
        self.assertEqual(resolve_principal("ok", Bare()), SERVICE_PRINCIPAL)
        self.assertIsNone(resolve_principal("no", Bare()))

    def test_socket_authenticate_reads_the_session_cookie_and_fails_closed_on_outage(self):
        cur = FakeCursor([make_user()])
        cur.add_session(SESSION)
        with mock.patch.object(security, "authenticator", build(Factory(cur))):
            self.assertTrue(socket_authenticate(None, f"anzma_session={SESSION}"))
            self.assertFalse(socket_authenticate({"token": "nope"}, None))
        with mock.patch.object(security, "authenticator", build(Factory(down=True))):
            self.assertFalse(socket_authenticate(None, f"anzma_session={SESSION}"))

    def test_socket_credential_extraction_supports_auth_payload_and_session_cookie(self):
        self.assertEqual(socket_token_from_auth({"token": SESSION}, None), SESSION)
        self.assertEqual(socket_token_from_auth(None, f"anzma_session={SESSION}"), SESSION)
        self.assertIsNone(socket_token_from_auth({"token": 7}, None))


if __name__ == "__main__":
    unittest.main()
