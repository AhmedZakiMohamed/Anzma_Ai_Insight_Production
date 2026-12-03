"""One-use invitation and administrator-issued password-reset credentials.

The raw 256-bit token is returned once to the caller; only its SHA-256 digest is persisted.
All functions accept a caller-owned cursor and leave transaction boundaries to the API layer.
"""
from __future__ import annotations

import json
import os
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from app.domain import auth_service
from app.domain.passwords import PasswordPolicyError, hash_password, validate_password

TOKEN_BYTES = 32
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{43}$")


@dataclass(frozen=True)
class IssuedToken:
    raw_token: str
    expires_at: datetime


class AccountTokenError(ValueError):
    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.status = status


def token_expiry(purpose: str, now: datetime) -> datetime:
    """Return the configured, purpose-specific expiry while retaining invite TTL compatibility."""
    if purpose == "password_reset":
        try:
            minutes = int(os.getenv("ANZMA_PASSWORD_RESET_TOKEN_MINUTES", "30"))
            if not 1 <= minutes <= 1440:
                minutes = 30
        except (TypeError, ValueError):
            minutes = 30
        return now + timedelta(minutes=minutes)
    try:
        value = int(os.getenv("ANZMA_INVITATION_TOKEN_HOURS",
                              os.getenv("ANZMA_ACCOUNT_TOKEN_HOURS", "72")))
        if not 1 <= value <= 720:
            value = 72
    except (TypeError, ValueError):
        value = 72
    return now + timedelta(hours=value)


def valid_token_shape(token: object) -> bool:
    return isinstance(token, str) and bool(_TOKEN_RE.fullmatch(token))


def issue(cur, *, user_id: int, purpose: str, created_by: int | None, expires_at: datetime | None = None,
          now: datetime | None = None) -> IssuedToken:
    if purpose not in {"invite", "password_reset"}:
        raise ValueError("Unsupported account-token purpose.")
    now = now or datetime.now(timezone.utc)
    expires_at = expires_at or token_expiry(purpose, now)
    if expires_at.tzinfo is None or expires_at <= now:
        raise AccountTokenError("ACCOUNT_TOKEN_EXPIRY_INVALID", "Expiry must be a future timezone-aware date.", 422)
    # Resend/reset invalidates the previous unused link before inserting the replacement.
    cur.execute("""UPDATE account_tokens SET revoked_at=%s
                     WHERE user_id=%s AND purpose=%s AND used_at IS NULL AND revoked_at IS NULL""",
                (now, user_id, purpose))
    raw = secrets.token_urlsafe(TOKEN_BYTES)
    digest = auth_service.hash_token(raw)
    cur.execute("""INSERT INTO account_tokens(user_id,purpose,token_hash,created_at,expires_at,created_by)
                   VALUES (%s,%s,%s,%s,%s,%s)""",
                (user_id, purpose, digest, now, expires_at, created_by))
    return IssuedToken(raw, expires_at)


def accept(cur, *, raw_token: object, password: object, purpose: str, source_ip: str | None = None,
           now: datetime | None = None) -> int:
    if not valid_token_shape(raw_token):
        raise AccountTokenError("ACCOUNT_TOKEN_INVALID", "This link is invalid or no longer available.")
    now = now or datetime.now(timezone.utc)
    digest = auth_service.hash_token(raw_token)
    cur.execute("""SELECT t.account_token_id,t.user_id,t.purpose,t.expires_at,t.used_at,t.revoked_at,
                          u.email,u.status
                     FROM account_tokens t JOIN users u USING(user_id)
                    WHERE t.token_hash=%s FOR UPDATE OF t,u""", (digest,))
    row = cur.fetchone()
    if (row is None or row["purpose"] != purpose or row["used_at"] is not None or
            row["revoked_at"] is not None or row["expires_at"] <= now):
        raise AccountTokenError("ACCOUNT_TOKEN_INVALID", "This link is invalid or no longer available.")
    if purpose == "invite" and row["status"] != "pending":
        raise AccountTokenError("ACCOUNT_TOKEN_INVALID", "This link is invalid or no longer available.")
    if purpose == "password_reset" and row["status"] != "active":
        raise AccountTokenError("ACCOUNT_TOKEN_INVALID", "This link is invalid or no longer available.")
    try:
        validate_password(password, email=row["email"])
    except PasswordPolicyError as exc:
        raise AccountTokenError("AUTH_PASSWORD_POLICY", str(exc), 422) from exc

    cur.execute("""UPDATE users SET password_hash=%s,auth_provider='local',external_subject=NULL,
                          status=CASE WHEN %s='invite' THEN 'active' ELSE status END,
                          failed_login_count=0,locked_until=NULL
                    WHERE user_id=%s""",
                (hash_password(password), purpose, row["user_id"]))
    cur.execute("UPDATE account_tokens SET used_at=%s WHERE account_token_id=%s", (now, row["account_token_id"]))
    if purpose == "password_reset":
        # A successful reset makes every other outstanding reset link unusable.
        cur.execute("""UPDATE account_tokens SET revoked_at=%s
                         WHERE user_id=%s AND purpose='password_reset'
                           AND account_token_id<>%s AND used_at IS NULL AND revoked_at IS NULL""",
                    (now, row["user_id"], row["account_token_id"]))
        auth_service.revoke_user_sessions(cur, row["user_id"], now=now)
    action = "auth.invite_accepted" if purpose == "invite" else "auth.password_reset"
    cur.execute(auth_service.SQL_AUDIT, (row["user_id"], row["email"], action, str(row["user_id"]),
                                        json.dumps({"method": "one_time_link"}), source_ip))
    return row["user_id"]
