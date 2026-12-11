"""Focused public account email route and role-scope checks."""
import unittest
from datetime import datetime, timezone
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import auth_api
from app.boxes.identity.impl import rbac
from app.boxes.identity.impl.email_service import EmailConfigurationError, EmailDeliveryError
from app.boxes.identity.impl.rate_limit import InMemoryTokenBucket, RateLimitSettings


class AccountEmailPublicApiTests(unittest.TestCase):
    def setUp(self):
        self.app = FastAPI()
        self.app.include_router(auth_api.router)
        self.client = TestClient(self.app)
        self.limiter = InMemoryTokenBucket(RateLimitSettings(60, 100), clock=lambda: 100.0)
        self.limiter_patch = mock.patch.object(auth_api, "account_token_rate_limiter", self.limiter)
        self.limiter_patch.start()
        self.addCleanup(self.limiter_patch.stop)

    def test_missing_mail_settings_fail_before_lookup_with_same_response_for_any_email(self):
        with mock.patch.object(auth_api.email_service, "settings",
                               side_effect=EmailConfigurationError("MAIL_HOST is required")), \
             mock.patch.object(auth_api, "default_connection") as connect:
            known = self.client.post("/auth/forgot-password", json={"email": "known@example.test"})
            unknown = self.client.post("/auth/forgot-password", json={"email": "unknown@example.test"})
        self.assertEqual((known.status_code, known.json()), (503, unknown.json()))
        self.assertEqual(known.json()["detail"]["code"], "ACCOUNT_EMAIL_NOT_CONFIGURED")
        connect.assert_not_called()

    def test_background_delivery_failure_log_does_not_include_recipient_token_or_url(self):
        recipient = "private.user@example.test"
        token = "A" * 43
        with mock.patch.object(auth_api.email_service, "send_password_reset",
                               side_effect=EmailDeliveryError("provider details")), \
             self.assertLogs("anzma.auth", level="ERROR") as captured:
            auth_api._email_reset_in_background(recipient, "Private User", token,
                                                datetime.now(timezone.utc), mock.Mock())
        logs = " ".join(captured.output)
        self.assertNotIn(recipient, logs)
        self.assertNotIn(token, logs)
        self.assertNotIn("provider details", logs)

    def test_forgot_password_rate_limit_returns_429_retry_after(self):
        limited = InMemoryTokenBucket(RateLimitSettings(60, 1), clock=lambda: 100.0)
        with mock.patch.object(auth_api, "account_token_rate_limiter", limited), \
             mock.patch.object(auth_api.email_service, "settings",
                               side_effect=EmailConfigurationError("MAIL_HOST is required")):
            response = self.client.post("/auth/forgot-password", json={"email": "x@example.test"})
            second = self.client.post("/auth/forgot-password", json={"email": "x@example.test"})
        self.assertEqual(response.status_code, 503)
        self.assertEqual(second.status_code, 429)
        self.assertIn("retry-after", second.headers)


class InvitationScopeTests(unittest.TestCase):
    def test_role_building_and_system_scopes_must_be_covered_by_inviter(self):
        target = [{"building_id": 7, "system_type_code": "CCTV"}]
        scoped_actor = mock.Mock(scopes=(rbac.Scope(7, "CCTV"),))
        self.assertTrue(auth_api._role_scope_is_assignable(target, scoped_actor))
        other_building = mock.Mock(scopes=(rbac.Scope(8, "CCTV"),))
        self.assertFalse(auth_api._role_scope_is_assignable(target, other_building))
        other_system = mock.Mock(scopes=(rbac.Scope(7, "HVAC"),))
        self.assertFalse(auth_api._role_scope_is_assignable(target, other_system))
        global_actor = mock.Mock(scopes=(rbac.Scope(None, None),))
        self.assertTrue(auth_api._role_scope_is_assignable(
            [{"building_id": None, "system_type_code": None}], global_actor))


if __name__ == "__main__":
    unittest.main()
