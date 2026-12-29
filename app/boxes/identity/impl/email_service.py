"""Configurable account email delivery with a replaceable transport boundary.

The application can start without SMTP settings. A send attempt validates all
configuration first and fails with a safe, actionable error if it is incomplete.
Only standard-library SMTP is included; tests inject a fake transport.
"""
from __future__ import annotations

import html
import logging
import re
import smtplib
import ssl
from dataclasses import dataclass
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import formataddr, parseaddr
from typing import Protocol

from app.boxes.config.api import MailConfigurationError as EmailConfigurationError  # noqa: F401
from app.boxes.config.api import MailSettings  # noqa: F401  (moved to the Config box; re-exported)
from urllib.parse import urlsplit

logger = logging.getLogger("anzma.email")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class EmailDeliveryError(RuntimeError):
    """Transport rejected or could not deliver a message."""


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

    def send_plain(self, recipient: str, subject: str, text_body: str, *, settings: MailSettings | None = None) -> None:
        """A text-only message (ticket emails)."""
        self._send(settings or self.settings(), recipient, subject, text_body, None)

    def _send(self, settings: MailSettings, recipient: str, subject: str, text_body: str, html_body: str | None) -> None:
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
        if html_body is not None:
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
