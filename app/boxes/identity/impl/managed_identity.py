"""Password and session primitives for managed local Anzma accounts.

Raw passwords, session tokens, and CSRF tokens are never persisted. The
deployment bearer token is accepted only by the one-time bootstrap flow.
"""
from __future__ import annotations

from dataclasses import dataclass
import base64
import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta, timezone

from app.boxes.config.api import config_box
from app.boxes.identity.impl.authorization import RoleGrant


SESSION_TTL = timedelta(hours=8)
_SCRYPT_N = 1 << 15
_SCRYPT_R = 8
_SCRYPT_P = 1
_EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


class IdentityError(ValueError):
    """Safe identity operation failure; messages contain no submitted secrets."""


@dataclass(frozen=True)
class Principal:
    user_id: str
    email: str
    display_name: str
    grants: tuple[RoleGrant, ...]


def validate_account(email: str, display_name: str, password: str) -> tuple[str, str]:
    if not isinstance(email, str) or len(email) > 320 or not _EMAIL_RE.fullmatch(email.strip()):
        raise IdentityError("Enter a valid email address.")
    normalized_email = email.strip().casefold()
    if not isinstance(display_name, str) or not 1 <= len(display_name.strip()) <= 160:
        raise IdentityError("Enter a display name between 1 and 160 characters.")
    if not isinstance(password, str) or len(password) < 12 or len(password) > 1024:
        raise IdentityError("Password must contain between 12 and 1024 characters.")
    return normalized_email, display_name.strip()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=_SCRYPT_N,
                            r=_SCRYPT_R, p=_SCRYPT_P, dklen=32)
    return "scrypt${}${}${}${}${}".format(
        _SCRYPT_N, _SCRYPT_R, _SCRYPT_P,
        base64.urlsafe_b64encode(salt).decode("ascii"),
        base64.urlsafe_b64encode(digest).decode("ascii"))


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n_raw, r_raw, p_raw, salt_raw, digest_raw = stored.split("$", 5)
        if scheme != "scrypt":
            return False
        n, r, p = int(n_raw), int(r_raw), int(p_raw)
        if n < (1 << 14) or n > (1 << 18) or r not in {8, 16} or p not in {1, 2}:
            return False
        salt = base64.urlsafe_b64decode(salt_raw.encode("ascii"))
        expected = base64.urlsafe_b64decode(digest_raw.encode("ascii"))
        actual = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=len(expected))
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError, UnicodeError, MemoryError):
        return False


def new_session_secret() -> str:
    return secrets.token_urlsafe(32)


def new_csrf_secret() -> str:
    return secrets.token_urlsafe(32)


def secret_hash(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def authenticate_deployment_token(value: str | None) -> bool:
    expected = config_box().auth().api_token
    return bool(value and len(expected) >= 32 and hmac.compare_digest(expected, value))


def create_bootstrap_administrator(connect, *, email: str, display_name: str,
                                   password: str, bootstrap_authorized: bool) -> Principal:
    if not bootstrap_authorized:
        raise IdentityError("Deployment bootstrap authorization failed.")
    normalized_email, display_name = validate_account(email, display_name, password)
    password_hash = hash_password(password)
    with connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(%s)", (915300411,))
        cur.execute("SELECT EXISTS(SELECT 1 FROM app_users) AS has_users")
        if cur.fetchone()["has_users"]:
            raise IdentityError("Initial administrator setup is already complete.")
        cur.execute(
            """INSERT INTO app_users(email, display_name, password_hash)
               VALUES (%s, %s, %s) RETURNING user_id""",
            (normalized_email, display_name, password_hash))
        user_id = cur.fetchone()["user_id"]
        cur.execute(
            """INSERT INTO app_user_role_grants
                   (user_id, role_code, building_codes, system_codes, data_categories)
               VALUES (%s, 'administrator', ARRAY['*'], ARRAY['*'], ARRAY['*'])""",
            (user_id,))
        cur.execute(
            """INSERT INTO app_authorization_audit
                   (actor_user_id, action_code, subject_type, subject_id, scope, outcome)
               VALUES (%s, 'INITIAL_ADMIN_CREATED', 'USER', %s, '{"scope":"*"}'::jsonb, 'SUCCESS')""",
            (user_id, str(user_id)))
    return Principal(str(user_id), normalized_email, display_name, ())


def create_session(connect, *, email: str, password: str,
                   now: datetime | None = None) -> tuple[Principal, str, str, datetime] | None:
    normalized_email = email.strip().casefold() if isinstance(email, str) else ""
    with connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT user_id, email, display_name, password_hash FROM app_users "
                    "WHERE lower(email)=%s AND active", (normalized_email,))
        row = cur.fetchone()
        if not row or not verify_password(password if isinstance(password, str) else "", row["password_hash"]):
            return None
        now = now or datetime.now(timezone.utc)
        expires = now + SESSION_TTL
        session_secret, csrf_secret = new_session_secret(), new_csrf_secret()
        cur.execute(
            """INSERT INTO app_sessions(session_hash, csrf_hash, user_id, expires_at)
               VALUES (%s, %s, %s, %s)""",
            (secret_hash(session_secret), secret_hash(csrf_secret), row["user_id"], expires))
        cur.execute("UPDATE app_users SET last_login_at=%s, updated_at=%s WHERE user_id=%s",
                    (now, now, row["user_id"]))
        principal = load_principal(cur, row)
    return principal, session_secret, csrf_secret, expires


def load_session(connect, secret: str | None) -> tuple[Principal, str] | None:
    if not secret or len(secret) > 256:
        return None
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT u.user_id, u.email, u.display_name, s.csrf_hash
                 FROM app_sessions s JOIN app_users u USING(user_id)
                WHERE s.session_hash=%s AND s.revoked_at IS NULL
                  AND s.expires_at > now() AND u.active""",
            (secret_hash(secret),))
        row = cur.fetchone()
        if not row:
            return None
        cur.execute("""UPDATE app_sessions SET last_seen_at=now()
                       WHERE session_hash=%s AND last_seen_at < now() - interval '5 minutes'""",
                    (secret_hash(secret),))
        return load_principal(cur, row), row["csrf_hash"]


def revoke_session(connect, secret: str | None) -> None:
    if not secret or len(secret) > 256:
        return
    with connect() as conn, conn.cursor() as cur:
        cur.execute("UPDATE app_sessions SET revoked_at=now() WHERE session_hash=%s AND revoked_at IS NULL",
                    (secret_hash(secret),))


def verify_csrf(secret: str | None, stored_hash: str | None) -> bool:
    if not secret or not stored_hash or len(secret) > 256:
        return False
    return hmac.compare_digest(secret_hash(secret), stored_hash)


def load_principal(cur, row) -> Principal:
    cur.execute(
        """SELECT role_code, building_codes, system_codes, data_categories
             FROM app_user_role_grants
            WHERE user_id=%s AND revoked_at IS NULL""",
        (row["user_id"],))
    grants = tuple(RoleGrant(
        role_code=item["role_code"],
        building_codes=frozenset(item["building_codes"] or ()),
        system_codes=frozenset(item["system_codes"] or ()),
        data_categories=frozenset(item["data_categories"] or ()))
        for item in cur.fetchall())
    return Principal(str(row["user_id"]), row["email"], row["display_name"], grants)


__all__ = ["IdentityError", "Principal", "authenticate_deployment_token", "create_bootstrap_administrator",
           "create_session", "hash_password", "load_session", "new_csrf_secret", "revoke_session",
           "secret_hash", "validate_account", "verify_csrf", "verify_password"]
