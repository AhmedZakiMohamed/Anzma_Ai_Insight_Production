"""Local-account login, lockout and server-side sessions (tables: users from 017, user_sessions from 018).

Every function takes an open cursor (dict rows) and NEVER commits: the caller owns the transaction. login() must be
committed even when it returns a failure, because the failure counter, the lock and the audit row are state that has
to persist.

No password, password hash or session token is logged or audited. The only raw token that ever leaves this module
is the one login() hands back once, for the cookie. The database stores only its SHA-256 digest.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import secrets
import string
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Mapping

from app.boxes.config.api import LoginSettings as AuthSettings  # the settings moved to the Config box; same name and fields
from app.boxes.identity.impl.passwords import MAX_LENGTH as PASSWORD_MAX_LENGTH
from app.boxes.identity.impl.passwords import (PasswordPolicyError, hash_password, needs_rehash, same_password,
                                               validate_password, verify_password)

SESSION_TOKEN_BYTES = 32
SESSION_TOKEN_LENGTH = len(secrets.token_urlsafe(SESSION_TOKEN_BYTES))  # 43
_TOKEN_ALPHABET = frozenset(string.ascii_letters + string.digits + "-_")
EMAIL_MAX = 254
USER_AGENT_MAX = 255
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

# Outcome codes. They are API error codes too (the HTTP layer maps them to statuses).
OK = "OK"
INVALID_CREDENTIALS = "AUTH_INVALID_CREDENTIALS"
ACCOUNT_LOCKED = "AUTH_ACCOUNT_LOCKED"
ACCOUNT_PENDING = "AUTH_ACCOUNT_PENDING"
ACCOUNT_DISABLED = "AUTH_ACCOUNT_DISABLED"
ACCOUNT_EXPIRED = "AUTH_ACCOUNT_EXPIRED"
PASSWORD_INCORRECT = "AUTH_CURRENT_PASSWORD_INCORRECT"   # change_password: the current password did not match
PASSWORD_POLICY = "AUTH_PASSWORD_POLICY"                 # change_password: same code as reset-password / accept-invite
PASSWORD_NOT_LOCAL = "AUTH_PASSWORD_NOT_LOCAL"           # change_password: the account has no local password (SSO-only)

SQL_SELECT_USER = """SELECT user_id, email, display_name, password_hash, auth_provider, status, expires_at,
                            failed_login_count, locked_until
                       FROM users WHERE email = %s FOR UPDATE"""
SQL_SET_FAILURES = "UPDATE users SET failed_login_count = %s, locked_until = %s WHERE user_id = %s"
SQL_LOGIN_SUCCESS = """UPDATE users SET failed_login_count = 0, locked_until = NULL, last_login_at = %s
                        WHERE user_id = %s"""
SQL_REHASH = "UPDATE users SET password_hash = %s WHERE user_id = %s"
SQL_PURGE_SESSIONS = "DELETE FROM user_sessions WHERE expires_at < %s"
SQL_INSERT_SESSION = """INSERT INTO user_sessions (user_id, token_hash, created_at, last_seen_at, expires_at,
                                                   source_ip, user_agent)
                        VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING session_id"""
SQL_SELECT_SESSION = """SELECT s.session_id, s.last_seen_at, s.expires_at AS session_expires_at,
                               u.user_id, u.email, u.display_name, u.status, u.expires_at AS user_expires_at
                          FROM user_sessions s JOIN users u ON u.user_id = s.user_id
                         WHERE s.token_hash = %s AND s.revoked_at IS NULL"""
SQL_TOUCH_SESSION = "UPDATE user_sessions SET last_seen_at = %s WHERE session_id = %s"
SQL_REVOKE_SESSION = """UPDATE user_sessions SET revoked_at = %s
                         WHERE token_hash = %s AND revoked_at IS NULL RETURNING user_id"""
SQL_SELECT_USER_BY_ID = """SELECT user_id, email, password_hash, auth_provider, failed_login_count, locked_until
                             FROM users WHERE user_id = %s FOR UPDATE"""
SQL_SET_PASSWORD = """UPDATE users SET password_hash = %s, failed_login_count = 0, locked_until = NULL
                       WHERE user_id = %s"""
SQL_REVOKE_OTHER_SESSIONS = """UPDATE user_sessions SET revoked_at = %s
                                WHERE user_id = %s AND session_id <> %s AND revoked_at IS NULL RETURNING session_id"""
SQL_REVOKE_USER_SESSIONS = """UPDATE user_sessions SET revoked_at = %s
                               WHERE user_id = %s AND revoked_at IS NULL RETURNING session_id"""
SQL_AUDIT = """INSERT INTO audit_log (actor_user_id, actor_email, action, target_type, target_id, detail, source_ip)
               VALUES (%s, %s, %s, 'user', %s, %s::jsonb, %s)"""


@dataclass(frozen=True)
class Principal:
    """Who is making a request. kind is 'user' (a person with an account) or 'service' (the legacy shared token)."""
    kind: str
    user_id: int | None = None
    email: str | None = None
    display_name: str | None = None
    session_id: int | None = None


@dataclass(frozen=True)
class LoginOutcome:
    ok: bool
    code: str
    retry_after: int | None = None
    token: str | None = None
    principal: Principal | None = None
    expires_at: datetime | None = None


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def looks_like_session_token(token: object) -> bool:
    """Cheap shape check so junk credentials never cost a database query."""
    return (isinstance(token, str) and len(token) == SESSION_TOKEN_LENGTH
            and all(ch in _TOKEN_ALPHABET for ch in token))


_dummy_hash: str | None = None


def _dummy() -> str:
    """A valid hash used to spend the same time on unknown/SSO-only accounts as on real ones."""
    global _dummy_hash
    if _dummy_hash is None:
        _dummy_hash = hash_password("anzma-timing-equalizer-not-a-password")
    return _dummy_hash


def _loggable_email(address: str) -> str | None:
    """People paste passwords into the email box. Only store the attempted value if it looks like an email."""
    return address if address and len(address) <= EMAIL_MAX and _EMAIL_RE.match(address) else None


def _audit(cur, action: str, *, user_id: int | None, email: str | None, detail: dict, source_ip: str | None) -> None:
    cur.execute(SQL_AUDIT, (user_id, email, action, None if user_id is None else str(user_id),
                            json.dumps(detail), source_ip))


def login(cur, *, email: str, password: str, source_ip: str | None = None, user_agent: str | None = None,
          settings: AuthSettings | None = None, now: datetime | None = None) -> LoginOutcome:
    cfg = settings or AuthSettings.from_env()
    now = now or utcnow()
    address = email.strip().lower() if isinstance(email, str) else ""
    if not isinstance(password, str) or len(password) > PASSWORD_MAX_LENGTH:
        password = ""  # never run the slow hash over an oversized input; an empty password cannot match anything

    row = None
    if address and len(address) <= EMAIL_MAX:
        cur.execute(SQL_SELECT_USER, (address,))
        row = cur.fetchone()
    if row is None:
        verify_password(password, _dummy())
        _audit(cur, "auth.login_failed", user_id=None, email=_loggable_email(address),
               detail={"reason": "unknown_user"}, source_ip=source_ip)
        return LoginOutcome(False, INVALID_CREDENTIALS)

    user_id, failed, locked_until = row["user_id"], row["failed_login_count"], row["locked_until"]
    if locked_until is not None and locked_until > now:
        wait = max(1, math.ceil((locked_until - now).total_seconds()))
        return LoginOutcome(False, ACCOUNT_LOCKED, retry_after=wait)  # no password check, lock is not extended
    if locked_until is not None:
        failed = 0  # the lock elapsed: start a fresh window

    stored = row["password_hash"] if row["auth_provider"] == "local" else None
    if stored:
        matches = verify_password(password, stored)
    else:
        verify_password(password, _dummy())
        matches = False

    if not matches:
        failed += 1
        if failed >= cfg.max_failures:
            cur.execute(SQL_SET_FAILURES, (failed, now + timedelta(minutes=cfg.lock_minutes), user_id))
            _audit(cur, "auth.login_failed", user_id=user_id, email=row["email"],
                   detail={"reason": "bad_password"}, source_ip=source_ip)
            _audit(cur, "auth.account_locked", user_id=user_id, email=row["email"],
                   detail={"failed_attempts": failed, "lock_minutes": cfg.lock_minutes}, source_ip=source_ip)
            return LoginOutcome(False, ACCOUNT_LOCKED, retry_after=cfg.lock_minutes * 60)
        cur.execute(SQL_SET_FAILURES, (failed, None, user_id))
        _audit(cur, "auth.login_failed", user_id=user_id, email=row["email"],
               detail={"reason": "bad_password"}, source_ip=source_ip)
        return LoginOutcome(False, INVALID_CREDENTIALS)

    # The password is right. Only now is it safe to say what is wrong with the account.
    code = None
    if row["status"] == "pending":
        code = ACCOUNT_PENDING
    elif row["status"] != "active":
        code = ACCOUNT_DISABLED
    elif row["expires_at"] is not None and row["expires_at"] <= now:
        code = ACCOUNT_EXPIRED
    if code is not None:
        cur.execute(SQL_SET_FAILURES, (0, None, user_id))
        _audit(cur, "auth.login_rejected", user_id=user_id, email=row["email"],
               detail={"reason": code}, source_ip=source_ip)
        return LoginOutcome(False, code)

    cur.execute(SQL_LOGIN_SUCCESS, (now, user_id))
    if needs_rehash(stored):
        cur.execute(SQL_REHASH, (hash_password(password), user_id))
    expires_at = now + timedelta(hours=cfg.session_hours)
    if row["expires_at"] is not None and row["expires_at"] < expires_at:
        expires_at = row["expires_at"]  # a time-limited account can never hold a session past its own expiry
    token = secrets.token_urlsafe(SESSION_TOKEN_BYTES)
    cur.execute(SQL_PURGE_SESSIONS, (now - timedelta(days=1),))
    agent = (user_agent or "")[:USER_AGENT_MAX] or None
    cur.execute(SQL_INSERT_SESSION, (user_id, hash_token(token), now, now, expires_at, source_ip, agent))
    session_id = cur.fetchone()["session_id"]
    _audit(cur, "auth.login_success", user_id=user_id, email=row["email"], detail={}, source_ip=source_ip)
    principal = Principal("user", user_id, row["email"], row["display_name"], session_id)
    return LoginOutcome(True, OK, token=token, principal=principal, expires_at=expires_at)


@dataclass(frozen=True)
class PasswordChangeOutcome:
    ok: bool
    code: str
    retry_after: int | None = None
    message: str | None = None   # only for PASSWORD_POLICY: the policy text, safe to show (never contains the password)


def change_password(cur, *, user_id: int, session_id: int | None, current_password: str, new_password: str,
                    source_ip: str | None = None, settings: AuthSettings | None = None,
                    now: datetime | None = None) -> PasswordChangeOutcome:
    """Change the password of the signed-in user and sign out every OTHER session. Never commits: the caller commits on every
    outcome, because a wrong current password feeds the same failure counter and lock as login() and must persist.
    Order: lock check, current password (wrong = counted, never says more), policy, must differ, then write."""
    cfg = settings or AuthSettings.from_env()
    now = now or utcnow()
    if not isinstance(current_password, str) or len(current_password) > PASSWORD_MAX_LENGTH:
        current_password = ""  # never run the slow hash over an oversized input; an empty password cannot match anything
    cur.execute(SQL_SELECT_USER_BY_ID, (user_id,))
    row = cur.fetchone()
    if row is None:
        return PasswordChangeOutcome(False, PASSWORD_INCORRECT)

    failed, locked_until = row["failed_login_count"], row["locked_until"]
    if locked_until is not None and locked_until > now:
        wait = max(1, math.ceil((locked_until - now).total_seconds()))
        return PasswordChangeOutcome(False, ACCOUNT_LOCKED, retry_after=wait)  # no password check, lock is not extended
    if locked_until is not None:
        failed = 0  # the lock elapsed: start a fresh window

    stored = row["password_hash"] if row["auth_provider"] == "local" else None
    if not stored:
        return PasswordChangeOutcome(False, PASSWORD_NOT_LOCAL)
    if not verify_password(current_password, stored):
        failed += 1
        if failed >= cfg.max_failures:
            cur.execute(SQL_SET_FAILURES, (failed, now + timedelta(minutes=cfg.lock_minutes), user_id))
            _audit(cur, "auth.password_change_failed", user_id=user_id, email=row["email"],
                   detail={"reason": "bad_current_password"}, source_ip=source_ip)
            _audit(cur, "auth.account_locked", user_id=user_id, email=row["email"],
                   detail={"failed_attempts": failed, "lock_minutes": cfg.lock_minutes}, source_ip=source_ip)
            return PasswordChangeOutcome(False, ACCOUNT_LOCKED, retry_after=cfg.lock_minutes * 60)
        cur.execute(SQL_SET_FAILURES, (failed, None, user_id))
        _audit(cur, "auth.password_change_failed", user_id=user_id, email=row["email"],
               detail={"reason": "bad_current_password"}, source_ip=source_ip)
        return PasswordChangeOutcome(False, PASSWORD_INCORRECT)

    # The current password is right: the failure window is over, whatever happens to the new one.
    if failed or locked_until is not None:
        cur.execute(SQL_SET_FAILURES, (0, None, user_id))
    try:
        validate_password(new_password, email=row["email"])
        if same_password(new_password, current_password):
            raise PasswordPolicyError("New password must be different from the current password.")
    except PasswordPolicyError as exc:
        return PasswordChangeOutcome(False, PASSWORD_POLICY, message=str(exc))

    cur.execute(SQL_SET_PASSWORD, (hash_password(new_password), user_id))
    revoked = 0
    if session_id is not None:
        cur.execute(SQL_REVOKE_OTHER_SESSIONS, (now, user_id, session_id))
        revoked = len(cur.fetchall())
    else:  # no current session to keep: fail safe and sign every session out
        revoked = revoke_user_sessions(cur, user_id, now=now)
    _audit(cur, "auth.password_changed", user_id=user_id, email=row["email"],
           detail={"other_sessions_revoked": revoked}, source_ip=source_ip)
    return PasswordChangeOutcome(True, OK)


def resolve_session(cur, token: str | None, *, settings: AuthSettings | None = None,
                    now: datetime | None = None) -> Principal | None:
    """The person behind a session token, or None. Re-checks the user's status on every call."""
    if not looks_like_session_token(token):
        return None
    cfg = settings or AuthSettings.from_env()
    now = now or utcnow()
    cur.execute(SQL_SELECT_SESSION, (hash_token(token),))
    row = cur.fetchone()
    if row is None or row["session_expires_at"] <= now:
        return None
    if row["status"] != "active":
        return None
    if row["user_expires_at"] is not None and row["user_expires_at"] <= now:
        return None
    if (now - row["last_seen_at"]).total_seconds() >= cfg.touch_seconds:
        cur.execute(SQL_TOUCH_SESSION, (now, row["session_id"]))
    return Principal("user", row["user_id"], row["email"], row["display_name"], row["session_id"])


def revoke_session(cur, token: str | None, *, source_ip: str | None = None, now: datetime | None = None) -> bool:
    """Sign one session out. True if a live session was revoked."""
    if not looks_like_session_token(token):
        return False
    now = now or utcnow()
    cur.execute(SQL_REVOKE_SESSION, (now, hash_token(token)))
    row = cur.fetchone()
    if row is None:
        return False
    _audit(cur, "auth.logout", user_id=row["user_id"], email=None, detail={}, source_ip=source_ip)
    return True


def revoke_user_sessions(cur, user_id: int, *, now: datetime | None = None) -> int:
    """Sign a user out everywhere (for the admin API to call when it disables or resets an account)."""
    cur.execute(SQL_REVOKE_USER_SESSIONS, (now or utcnow(), user_id))
    return len(cur.fetchall())
