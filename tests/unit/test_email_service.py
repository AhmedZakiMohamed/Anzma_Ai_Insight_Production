"""Tests for account email configuration, templates, and the replaceable SMTP transport."""
import os
import unittest
from datetime import datetime, timezone
from email.message import EmailMessage
from unittest import mock

from app.boxes.identity.impl import email_service as module
from app.boxes.identity.impl.email_service import EmailConfigurationError, EmailDeliveryError, EmailService, MailSettings


VALID_ENV = {
    "MAIL_PROVIDER": "smtp",
    "MAIL_HOST": "smtp.example.test",
    "MAIL_PORT": "587",
    "MAIL_USERNAME": "mailer@example.test",
    "MAIL_PASSWORD": "test-only-secret",
    "MAIL_SECURITY": "starttls",
    "MAIL_FROM_EMAIL": "noreply@example.test",
    "MAIL_FROM_NAME": "Anzma",
    "MAIL_TIMEOUT_SECONDS": "15",
    "FRONTEND_URL": "https://app.example.test",
    "INVITATION_ACCEPT_PATH": "/accept-invitation",
    "PASSWORD_RESET_PATH": "/reset-password",
    "ANZMA_ENVIRONMENT": "production",
}


class CapturingTransport:
    def __init__(self, error=None):
        self.messages = []
        self.error = error

    def send(self, message: EmailMessage, settings: MailSettings):
        self.messages.append((message, settings))
        if self.error:
            raise self.error


class MailSettingsTests(unittest.TestCase):
    def test_import_and_service_construction_do_not_require_smtp_credentials(self):
        service = EmailService(CapturingTransport())
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(EmailConfigurationError):
                service.settings()

    def test_configuration_parses_starttls_and_implicit_tls_modes(self):
        with mock.patch.dict(os.environ, VALID_ENV, clear=True):
            starttls = MailSettings.from_env()
        self.assertEqual((starttls.host, starttls.port, starttls.security),
                         ("smtp.example.test", 587, "starttls"))
        with mock.patch.dict(os.environ, {**VALID_ENV, "MAIL_SECURITY": "ssl", "MAIL_PORT": "465"}, clear=True):
            implicit_tls = MailSettings.from_env()
        self.assertEqual((implicit_tls.port, implicit_tls.security), (465, "ssl"))

    def test_invalid_or_unsafe_configuration_is_rejected_without_echoing_password(self):
        cases = [
            {**VALID_ENV, "MAIL_PORT": "0"},
            {**VALID_ENV, "MAIL_SECURITY": "plain"},
            {**VALID_ENV, "MAIL_PASSWORD": ""},
            {**VALID_ENV, "FRONTEND_URL": "http://app.example.test"},
            {**VALID_ENV, "INVITATION_ACCEPT_PATH": "//evil.example/path"},
        ]
        for values in cases:
            with self.subTest(values={key: value for key, value in values.items() if key != "MAIL_PASSWORD"}):
                with mock.patch.dict(os.environ, values, clear=True):
                    with self.assertRaises(EmailConfigurationError) as raised:
                        MailSettings.from_env()
                self.assertNotIn("test-only-secret", str(raised.exception))


class AccountEmailTemplateTests(unittest.TestCase):
    def setUp(self):
        self.transport = CapturingTransport()
        self.service = EmailService(self.transport)
        self.env = mock.patch.dict(os.environ, VALID_ENV, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.expiry = datetime(2026, 12, 3, 12, 30, tzinfo=timezone.utc)

    def test_invitation_template_has_safe_link_text_and_escaped_html_name(self):
        self.service.send_invitation("new.user@example.test", "<Admin & Operator>", "A" * 43, self.expiry)
        message, _ = self.transport.messages[0]
        self.assertEqual(message["To"], "new.user@example.test")
        self.assertEqual(message["Subject"], "Your Anzma account invitation")
        bodies = list(message.iter_parts())
        plain, html_part = bodies[0].get_content(), bodies[1].get_content()
        self.assertIn("https://app.example.test/accept-invitation#token=" + "A" * 43, plain)
        self.assertIn("&lt;Admin &amp; Operator&gt;", html_part)
        self.assertNotIn("<Admin & Operator>", html_part)
        self.assertIn("expires 2026-12-03 12:30 UTC", plain)

    def test_password_reset_uses_reset_path_and_says_ignore_unrequested_email(self):
        self.service.send_password_reset("user@example.test", "User", "B" * 43, self.expiry)
        message, _ = self.transport.messages[0]
        self.assertEqual(message["Subject"], "Reset your Anzma password")
        self.assertIn("https://app.example.test/reset-password#token=" + "B" * 43,
                      message.get_body(preferencelist=("plain",)).get_content())
        self.assertIn("If you did not request this", message.get_body(preferencelist=("plain",)).get_content())

    def test_transport_rejection_is_not_reported_as_delivery_success(self):
        service = EmailService(CapturingTransport(EmailDeliveryError("refused")))
        with self.assertRaises(EmailDeliveryError):
            service.send_invitation("new.user@example.test", "User", "A" * 43, self.expiry)


class SMTPTransportTests(unittest.TestCase):
    def _settings(self, security):
        return MailSettings.from_env({**VALID_ENV, "MAIL_SECURITY": security,
                                      "MAIL_PORT": "465" if security == "ssl" else "587"})

    def test_starttls_transport_performs_ehlo_tls_login_and_send(self):
        client = mock.MagicMock()
        client.send_message.return_value = {}
        context = object()
        message = EmailMessage()
        with mock.patch.object(module.ssl, "create_default_context", return_value=context), \
             mock.patch.object(module.smtplib, "SMTP") as smtp:
            smtp.return_value.__enter__.return_value = client
            module.SMTPTransport().send(message, self._settings("starttls"))
        client.ehlo.assert_any_call()
        client.starttls.assert_called_once_with(context=context)
        client.login.assert_called_once_with("mailer@example.test", "test-only-secret")
        client.send_message.assert_called_once_with(message)

    def test_implicit_tls_uses_verified_context_and_never_plain_smtp(self):
        client = mock.MagicMock()
        client.send_message.return_value = {}
        context = object()
        message = EmailMessage()
        with mock.patch.object(module.ssl, "create_default_context", return_value=context), \
             mock.patch.object(module.smtplib, "SMTP_SSL") as smtp_ssl, \
             mock.patch.object(module.smtplib, "SMTP") as smtp:
            smtp_ssl.return_value.__enter__.return_value = client
            module.SMTPTransport().send(message, self._settings("ssl"))
        smtp_ssl.assert_called_once_with("smtp.example.test", 465, timeout=15.0, context=context)
        smtp.assert_not_called()
        client.send_message.assert_called_once_with(message)


if __name__ == "__main__":
    unittest.main()
