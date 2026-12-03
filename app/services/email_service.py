"""Configurable account email delivery with a replaceable transport boundary.

The application can start without SMTP settings. A send attempt validates all
configuration first and fails with a safe, actionable error if it is incomplete.
Only standard-library SMTP is included; tests inject a fake transport.
"""
from __future__ import annotations

import html
import logging
import os
import re
import smtplib
import ssl
from dataclasses import dataclass
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import formataddr, parseaddr
from typing import Protocol
from urllib.parse import urlsplit

logger = logging.getLogger("anzma.email")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class EmailConfigurationError(ValueError):
    """Mail settings are absent or invalid; never includes secret values."""


class EmailDeliveryError(RuntimeError):
    """Transport rejected or could not deliver a message."""


@dataclass(frozen=True)
class MailSettings:
    provider: str
    host: str
    port: int
    username: str | None
    password: str | None
    security: str
    from_email: str
    from_name: str
    timeout_seconds: float
    frontend_url: str
    invitation_accept_path: str
    password_reset_path: str
    environment: str

    @classmethod
    def from_env(cls, environ=None) -> "MailSettings":
        values = os.environ if environ is None else environ
        provider = str(values.get("MAIL_PROVIDER", "smtp")).strip().lower()
        if provider != "smtp":
            raise EmailConfigurationError("MAIL_PROVIDER must be smtp; no other transport is configured yet.")

        host = str(values.get("MAIL_HOST", "")).strip()
        raw_port = str(values.get("MAIL_PORT", "")).strip()
        from_email = str(values.get("MAIL_FROM_EMAIL", "")).strip()
        username = str(values.get("MAIL_USERNAME", "")).strip() or None
        password = str(values.get("MAIL_PASSWORD", "")) or None
        security = str(values.get("MAIL_SECURITY", "starttls")).strip().lower()
        from_name = str(values.get("MAIL_FROM_NAME", "Anzma")).strip()
        raw_timeout = str(values.get("MAIL_TIMEOUT_SECONDS", "15")).strip()
        frontend_url = str(values.get("FRONTEND_URL", "")).strip().rstrip("/")
        invite_path = str(values.get("INVITATION_ACCEPT_PATH", "/accept-invitation")).strip()
        reset_path = str(values.get("PASSWORD_RESET_PATH", "/reset-password")).strip()
        environment = str(values.get("ANZMA_ENVIRONMENT", "development")).strip().lower()

        if not host or any(ch in host for ch in "\r\n\x00"):
            raise EmailConfigurationError("MAIL_HOST is required and must be a valid host name.")
        try:
            port = int(raw_port)
        except ValueError as exc:
            raise EmailConfigurationError("MAIL_PORT must be an integer from 1 through 65535.") from exc
        if not 1 <= port <= 65535:
            raise EmailConfigurationError("MAIL_PORT must be an integer from 1 through 65535.")
        if security not in {"starttls", "ssl", "tls"}:
            raise EmailConfigurationError("MAIL_SECURITY must be starttls or ssl/tls.")
        if bool(username) != bool(password):
            raise EmailConfigurationError("MAIL_USERNAME and MAIL_PASSWORD must be configured together.")
        parsed_name, parsed_email = parseaddr(from_email)
        if not parsed_email or not _EMAIL_RE.fullmatch(parsed_email) or parsed_email != from_email:
            raise EmailConfigurationError("MAIL_FROM_EMAIL must be a valid email address.")
        if not from_name or any(ch in from_name for ch in "\r\n\x00"):
            raise EmailConfigurationError("MAIL_FROM_NAME must be non-empty and cannot contain line breaks.")
        if not frontend_url:
            raise EmailConfigurationError("FRONTEND_URL is required to build account links.")
        parts = urlsplit(frontend_url)
        if parts.scheme not in {"http", "https"} or not parts.netloc or parts.username or parts.password or parts.query or parts.fragment:
            raise EmailConfigurationError("FRONTEND_URL must be an http(s) origin without credentials, query, or fragment.")
        if environment == "production" and parts.scheme != "https":
            raise EmailConfigurationError("FRONTEND_URL must use https in production.")
        if environment != "production" and parts.hostname in {"0.0.0.0", "::"}:
            raise EmailConfigurationError("FRONTEND_URL must be reachable by the email recipient.")
        for label, path in (("INVITATION_ACCEPT_PATH", invite_path), ("PASSWORD_RESET_PATH", reset_path)):
            if not path.startswith("/") or path.startswith("//") or any(ch in path for ch in "\r\n\x00?#"):
                raise EmailConfigurationError(f"{label} must be an absolute application path beginning with one slash.")
        try:
            timeout = float(raw_timeout)
        except ValueError as exc:
            raise EmailConfigurationError("MAIL_TIMEOUT_SECONDS must be a positive number.") from exc
        if not 0 < timeout <= 120:
            raise EmailConfigurationError("MAIL_TIMEOUT_SECONDS must be greater than zero and at most 120.")
        return cls(provider, host, port, username, password, security, from_email, from_name,
                   timeout, frontend_url, invite_path, reset_path, environment)


class EmailTransport(Protocol):
    def send(self, message: EmailMessage, settings: MailSettings) -> None: ...


class SMTPTransport:
    """SMTP with certificate verification enabled for both STARTTLS and implicit TLS."""

    def send(self, message: EmailMessage, settings: MailSettings) -> None:
        context = ssl.create_default_context()
        try:
            if settings.security in {"ssl", "tls"}:
                with smtplib.SMTP_SSL(settings.host, settings.port, timeout=settings.timeout_seconds,
                                      context=context) as client:
                    self._send_authenticated(client, message, settings)
            else:
                with smtplib.SMTP(settings.host, settings.port, timeout=settings.timeout_seconds) as client:
                    client.ehlo()
                    client.starttls(context=context)
                    client.ehlo()
                    self._send_authenticated(client, message, settings)
        except (OSError, smtplib.SMTPException) as exc:
            # Deliberately omit exception text: SMTP libraries may include server details.
            logger.error("SMTP delivery failed (exception_type=%s).", type(exc).__name__)
            raise EmailDeliveryError("The email provider could not accept the message.") from exc

    @staticmethod
    def _send_authenticated(client, message: EmailMessage, settings: MailSettings) -> None:
        if settings.username is not None:
            client.login(settings.username, settings.password)
        refused = client.send_message(message)
        if refused:
            raise EmailDeliveryError("The email provider refused one or more recipients.")


class EmailService:
    def __init__(self, transport: EmailTransport | None = None):
        self.transport = transport or SMTPTransport()

    def settings(self) -> MailSettings:
        return MailSettings.from_env()

    @staticmethod
    def account_link(settings: MailSettings, purpose: str, token: str) -> str:
        path = settings.invitation_accept_path if purpose == "invite" else settings.password_reset_path
        return f"{settings.frontend_url}{path}#token={token}"

    def send_invitation(self, recipient: str, display_name: str, token: str, expires_at: datetime,
                        *, settings: MailSettings | None = None) -> None:
        cfg = settings or self.settings()
        link = self.account_link(cfg, "invite", token)
        expiry = _expiry_text(expires_at)
        safe_name = html.escape(display_name or "there")
        self._send(cfg, recipient, "Your Anzma account invitation",
                   f"Hello {display_name or 'there'},\n\nAn administrator invited you to Anzma. Accept the invitation and create your password using this link:\n{link}\n\nThis link expires {expiry}. If you were not expecting this invitation, you can ignore this email.\n",
                   f"<p>Hello {safe_name},</p><p>An administrator invited you to Anzma. Accept the invitation and create your password using the link below.</p><p><a href=\"{html.escape(link, quote=True)}\">Accept invitation</a></p><p>This link expires {html.escape(expiry)}.</p><p>If you were not expecting this invitation, you can ignore this email.</p>")

    def send_password_reset(self, recipient: str, display_name: str, token: str, expires_at: datetime,
                            *, settings: MailSettings | None = None) -> None:
        cfg = settings or self.settings()
        link = self.account_link(cfg, "password_reset", token)
        expiry = _expiry_text(expires_at)
        safe_name = html.escape(display_name or "there")
        self._send(cfg, recipient, "Reset your Anzma password",
                   f"Hello {display_name or 'there'},\n\nA password reset was requested for your Anzma account. Set a new password using this link:\n{link}\n\nThis link expires {expiry}. If you did not request this, you can ignore this email.\n",
                   f"<p>Hello {safe_name},</p><p>A password reset was requested for your Anzma account. Set a new password using the link below.</p><p><a href=\"{html.escape(link, quote=True)}\">Reset password</a></p><p>This link expires {html.escape(expiry)}.</p><p>If you did not request this, you can ignore this email.</p>")

    def _send(self, settings: MailSettings, recipient: str, subject: str, text_body: str, html_body: str) -> None:
        parsed_name, parsed_email = parseaddr(recipient)
        if not parsed_email or not _EMAIL_RE.fullmatch(parsed_email) or parsed_email != recipient:
            raise EmailConfigurationError("The recipient address is invalid.")
        if any(ch in subject for ch in "\r\n\x00"):
            raise EmailConfigurationError("The email subject is invalid.")
        message = EmailMessage()
        message["From"] = formataddr((settings.from_name, settings.from_email))
        message["To"] = recipient
        message["Subject"] = subject
        message.set_content(text_body)
        message.add_alternative(html_body, subtype="html")
        try:
            self.transport.send(message, settings)
        except EmailConfigurationError:
            raise
        except EmailDeliveryError:
            raise
        except Exception as exc:
            logger.error("Email delivery failed (exception_type=%s).", type(exc).__name__)
            raise EmailDeliveryError("The email provider could not accept the message.") from exc


def _expiry_text(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


email_service = EmailService()
