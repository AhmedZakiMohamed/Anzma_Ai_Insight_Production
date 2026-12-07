"""Replaceable authentication for normal Core REST and Socket.IO access.

Two credentials are accepted, in this order:
  1. the legacy shared bearer secret ANZMA_API_TOKEN (a 'service' principal) while ANZMA_LEGACY_TOKEN_ENABLED is
     true (the default during the transition to per-user accounts; set it to false to retire the shared secret);
  2. a per-user session token (cookie ``anzma_session`` or ``Authorization: Bearer``), checked against the
     user_sessions table on every request.
authenticate() keeps its boolean contract; resolve() additionally says WHO is calling.
"""

from __future__ import annotations

import hmac
import logging
import os
from http.cookies import SimpleCookie
from typing import Protocol
from urllib.parse import urlsplit

from fastapi import HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware

from app.domain.auth_service import AuthSettings, Principal, looks_like_session_token, resolve_session, utcnow

SERVICE_PRINCIPAL = Principal(kind="service")


class AuthBackendUnavailable(RuntimeError):
    """The credential store (the database) cannot be reached. Callers answer 503, never 401."""


class Authenticator(Protocol):
    def authenticate(self, token: str | None) -> bool: ...


_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})


def env_flag(name: str, default: bool = False, environ=None) -> bool:
    """One parser for on/off settings, so startup validation and runtime code always agree."""
    values = os.environ if environ is None else environ
    raw = values.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in _TRUE_VALUES


def cookie_secure(environ=None) -> bool:
    """Whether browser session cookies carry the Secure flag (required behind HTTPS)."""
    return env_flag("ANZMA_COOKIE_SECURE", False, environ)


def legacy_token_enabled(environ=None) -> bool:
    values = os.environ if environ is None else environ
    return values.get("ANZMA_LEGACY_TOKEN_ENABLED", "true").strip().lower() not in {"0", "false", "no", "off"}


_SERVICE_ROUTES = frozenset({("POST", "/events"), ("POST", "/alerts/run")})


def service_route_allowed(method: str, path: str) -> bool:
    """Allow the shared machine credential only on the existing write/control endpoints."""
    return (method.upper(), path) in _SERVICE_ROUTES


def validate_security_configuration(environ=None) -> None:
    """Fail closed for explicitly production deployments; retain local HTTP demo defaults.

    Turning authentication off is allowed only when the operator explicitly marks the
    install as a local demo (ANZMA_ENVIRONMENT=local). The "development" default is not
    enough, so a real site cannot boot with no RBAC or audit by accident (review finding H6).
    """
    values = os.environ if environ is None else environ
    environment = values.get("ANZMA_ENVIRONMENT", "development").strip().lower()
    if env_flag("ANZMA_AUTH_DISABLED", False, values) and environment != "local":
        raise RuntimeError("ANZMA_AUTH_DISABLED=true is allowed only with ANZMA_ENVIRONMENT=local "
                           "(a local demo); set ANZMA_AUTH_DISABLED=false for any other install.")
    if environment != "production":
        return
    if not cookie_secure(values):
        raise RuntimeError("ANZMA_COOKIE_SECURE must be true in production behind HTTPS.")
    if legacy_token_enabled(values) and len(values.get("ANZMA_API_TOKEN", "")) < 32:
        raise RuntimeError("ANZMA_API_TOKEN must contain at least 32 characters when service auth is enabled.")


def db_error_types() -> tuple:
    """Every 'database unreachable / connection lost' exception class of the installed drivers (empty if none)."""
    try:
        from app.adapters.database import db_adapter as da
        return tuple(da.OPERATIONAL_ERRORS) + (da.DatabaseUnavailable,)
    except Exception:
        return ()


def default_connection():
    """Open a dict-row connection from the PG* environment variables, like the rest of the Core."""
    from app.adapters.database import db_adapter as da
    try:
        return da.connect(host=os.getenv("PGHOST", "localhost"), port=os.getenv("PGPORT", "5432"),
                          dbname=os.getenv("PGDATABASE", "anzma"), user=os.getenv("PGUSER", "postgres"),
                          password=os.getenv("PGPASSWORD", ""))
    except da.DatabaseUnavailable as exc:
        raise AuthBackendUnavailable(str(exc)) from exc


class EnvironmentBearerAuthenticator:
    """Compare a deployment-provided bearer secret without logging or storing it."""

    def authenticate(self, token: str | None) -> bool:
        if not legacy_token_enabled():
            return False
        expected = os.getenv("ANZMA_API_TOKEN", "")
        return bool(len(expected) >= 32 and token and hmac.compare_digest(expected, token))


class SessionAuthenticator:
    """Per-user sessions stored in user_sessions (migration 018). One indexed query per request."""

    def __init__(self, connection_factory=None, settings: AuthSettings | None = None, clock=None):
        self._factory = connection_factory
        self._settings = settings
        self._clock = clock or utcnow

    def resolve(self, token: str | None) -> Principal | None:
        if not looks_like_session_token(token):
            return None  # junk never costs a database query
        conn = None
        try:
            conn = (self._factory or default_connection)()
            with conn.cursor() as cur:
                principal = resolve_session(cur, token, settings=self._settings, now=self._clock())
            conn.commit()  # persists the throttled last_seen_at update
            return principal
        except AuthBackendUnavailable:
            raise
        except Exception as exc:
            if isinstance(exc, db_error_types()):
                raise AuthBackendUnavailable(str(exc)[:200]) from exc
            raise
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    def authenticate(self, token: str | None) -> bool:
        return self.resolve(token) is not None


class CompositeAuthenticator:
    """Legacy shared secret first (cheap, works even if the database is down), then per-user sessions."""

    def __init__(self, legacy, session):
        self.legacy, self.session = legacy, session

    def resolve(self, token: str | None) -> Principal | None:
        if not token:
            return None
        if self.legacy.authenticate(token):
            return SERVICE_PRINCIPAL
        return self.session.resolve(token)

    def authenticate(self, token: str | None) -> bool:
        return self.resolve(token) is not None


authenticator: Authenticator = CompositeAuthenticator(EnvironmentBearerAuthenticator(), SessionAuthenticator())


def resolve_principal(token: str | None, auth=None) -> Principal | None:
    """Who is behind this credential, or None. Works with any Authenticator (a bare one counts as 'service')."""
    auth = authenticator if auth is None else auth
    resolver = getattr(auth, "resolve", None)
    if resolver is not None:
        return resolver(token)
    return SERVICE_PRINCIPAL if auth.authenticate(token) else None


def cors_origins_from_env(environ=None, log: logging.Logger | None = None) -> list[str]:
    """Return exact valid HTTP(S) origins; invalid entries are ignored with a warning."""
    values = os.environ if environ is None else environ
    sink = logging.getLogger("anzma") if log is None else log
    result = []
    for raw in values.get("ANZMA_CORS_ALLOWED_ORIGINS", "").split(","):
        origin = raw.strip()
        if not origin:
            continue
        try:
            parsed = urlsplit(origin)
            valid = ("*" not in origin and parsed.scheme in {"http", "https"} and bool(parsed.hostname)
                     and parsed.username is None and parsed.password is None and parsed.path == ""
                     and not parsed.query and not parsed.fragment and "?" not in origin and "#" not in origin
                     and not any(ch.isspace() for ch in origin) and not parsed.netloc.endswith(":"))
            port = parsed.port
            if port is not None and not 1 <= port <= 65535:
                valid = False
            if valid:
                hostname = parsed.hostname.lower()
                host = f"[{hostname}]" if ":" in hostname else hostname
                if port is not None and port != (80 if parsed.scheme == "http" else 443):
                    host += f":{port}"
                origin = f"{parsed.scheme.lower()}://{host}"
        except ValueError:
            valid = False
        if not valid:
            sink.warning("Ignoring invalid origin in ANZMA_CORS_ALLOWED_ORIGINS.")
            continue
        if origin not in result:
            result.append(origin)
    return result


def configure_cors(app, origins: list[str]) -> None:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )


def socketio_cors_origins(origins: list[str]):
    """Engine.IO None means same-origin validation; explicit lists are exact allowlists."""
    return origins if origins else None


def token_from_authorization(value: str | None) -> str | None:
    if not value:
        return None
    scheme, separator, token = value.partition(" ")
    if not separator or scheme.lower() != "bearer":
        return None
    return token.strip() or None


def require_api_auth(request: Request) -> None:
    """FastAPI dependency for ordinary user/control API routes."""
    if os.getenv("ANZMA_AUTH_DISABLED", "false").strip().lower() in {"1", "true", "yes", "on"}:
        return
    authorization = request.headers.get("authorization")
    token = token_from_authorization(authorization)
    if not authorization:
        raise HTTPException(401, detail={"code": "AUTH_MISSING", "message": "Bearer credentials are required."},
                            headers={"WWW-Authenticate": "Bearer"})
    if not authenticator.authenticate(token):
        raise HTTPException(401, detail={"code": "AUTH_INVALID", "message": "Bearer credentials are invalid."},
                            headers={"WWW-Authenticate": "Bearer"})


def socket_token_from_auth(auth: dict | None, cookie_header: str | None = None) -> str | None:
    """Extract a Socket.IO token from its auth payload or the existing session cookie."""
    token = auth.get("token") if isinstance(auth, dict) else None
    if isinstance(token, str) and token:
        return token
    if not token and cookie_header:
        try:
            cookie = SimpleCookie()
            cookie.load(cookie_header)
            token = cookie.get("anzma_session").value if cookie.get("anzma_session") else None
        except Exception:
            token = None
    return token if isinstance(token, str) and token else None


def socket_authenticate(auth: dict | None, cookie_header: str | None = None) -> bool:
    if os.getenv("ANZMA_AUTH_DISABLED", "false").strip().lower() in {"1", "true", "yes", "on"}:
        return True
    token = socket_token_from_auth(auth, cookie_header)
    try:
        principal = resolve_principal(token, authenticator)
        return principal is not None and principal.kind == "user"
    except AuthBackendUnavailable:
        return False
