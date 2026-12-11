"""Browser sign-in for local accounts: POST /auth/login and GET /auth/me.

Sign-out (POST /auth/logout) and the session-cookie exchange (POST /auth/session) were moved here from main.py in step 11;
logout calls revoke_cookie_session() below. Passwords are only ever read from the JSON body, never logged, never
echoed back. Failures are deliberately generic where a more specific message would help someone guessing.
"""
from __future__ import annotations

import logging
import json
import re
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Header, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel

from app.boxes.config.api import config_box
from app.boxes.identity.api import (AuthBackendUnavailable, EmailConfigurationError, EmailDeliveryError, InMemoryTokenBucket, MailSettings,
                                    RateLimitSettings, account_tokens, auth_service, cookie_secure, db_error_types,
                                    default_connection, email_service, rbac, resolve_principal, token_from_authorization)

SESSION_COOKIE = "anzma_session"
MAX_BODY_BYTES = 8192
logger = logging.getLogger("anzma.auth")
router = APIRouter()
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _login_rate_settings() -> RateLimitSettings:
    return config_box().login_rate_limit()


def _account_link_rate_settings() -> RateLimitSettings:
    return config_box().account_link_rate_limit(log=logger)


# Per client address, per process. Behind a reverse proxy every request may share the proxy's address: see
# docs/TLS_REVERSE_PROXY.md before relying on this limit; the per-account lockout in auth_service does not depend on it.
login_rate_limiter = InMemoryTokenBucket(_login_rate_settings())
account_token_rate_limiter = InMemoryTokenBucket(_account_link_rate_settings())


class LoginRequest(BaseModel):
    # Deliberately loose (Any, with empty defaults): pydantic's 422 body echoes the submitted value back in "input",
    # which would send a password back over the wire. auth_service treats a non-string as an empty value instead.
    email: Any = ""
    password: Any = ""


class AccountTokenRequest(BaseModel):
    # Avoid FastAPI validation responses echoing a submitted secret in its "input" field.
    token: Any = None
    password: Any = None


class InviteRequest(BaseModel):
    email: str
    display_name: str
    roles: list[str]
    expires_at: datetime | None = None


_FORGOT_PASSWORD_RESPONSE = {
    "status": "accepted",
    "message": "If an eligible account exists, the password-reset request has been accepted.",
}


_STATUS = {
    auth_service.INVALID_CREDENTIALS: 401,
    auth_service.ACCOUNT_LOCKED: 429,
    auth_service.ACCOUNT_PENDING: 403,
    auth_service.ACCOUNT_DISABLED: 403,
    auth_service.ACCOUNT_EXPIRED: 403,
}


def _message(code: str, retry_after: int | None) -> str:
    if code == auth_service.ACCOUNT_LOCKED:
        minutes = max(1, -(-(retry_after or 60) // 60))
        return f"Too many failed attempts. Try again in about {minutes} minute(s)."
    return {
        auth_service.INVALID_CREDENTIALS: "Email or password is incorrect.",
        auth_service.ACCOUNT_PENDING: "Your account is waiting for an administrator to approve it.",
        auth_service.ACCOUNT_DISABLED: "This account is disabled. Contact your administrator.",
        auth_service.ACCOUNT_EXPIRED: "This account has expired. Contact your administrator.",
    }.get(code, "Sign-in failed.")


def _error(status: int, code: str, message: str, retry_after: int | None = None) -> JSONResponse:
    headers = {"Retry-After": str(retry_after)} if retry_after else None
    return JSONResponse(status_code=status, content={"detail": {"code": code, "message": message}}, headers=headers)


def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _cookie_secure() -> bool:
    return cookie_secure()


def _account_error(exc: account_tokens.AccountTokenError) -> JSONResponse:
    return JSONResponse(status_code=exc.status, content={"detail": {"code": exc.code, "message": str(exc)}})


def _token_audit(cur, *, actor_id: int | None, actor_email: str | None, action: str, user_id: int,
                 detail: dict, source_ip: str | None) -> None:
    cur.execute(auth_service.SQL_AUDIT, (actor_id, actor_email, action, str(user_id), json.dumps(detail), source_ip))


def _actor(request: Request):
    principal = getattr(request.state, "principal", None)
    authz = getattr(request.state, "authorization", None)
    if principal is None or principal.kind != "user" or authz is None or not authz.allows("users.manage"):
        return None
    return principal, authz


def _link(path: str, raw_token: str) -> str:
    # Relative URL keeps host-header values out of generated links. Secret is in a fragment, never a request path.
    return f"{path}#token={raw_token}"


def _email_error_response(exc: Exception) -> JSONResponse:
    if isinstance(exc, EmailConfigurationError):
        logger.error("Account email is not configured: %s", str(exc))
        return _error(503, "ACCOUNT_EMAIL_NOT_CONFIGURED",
                      "Account email is not configured. Ask an administrator to check the mail settings.")
    logger.error("Account email delivery failed (exception_type=%s).", type(exc).__name__)
    return _error(503, "ACCOUNT_EMAIL_DELIVERY_FAILED",
                  "The account change was saved, but the email provider did not accept the message. Retry after checking mail settings.")


def _email_reset_in_background(recipient: str, display_name: str, raw_token: str,
                               expires_at: datetime, settings: MailSettings) -> None:
    try:
        email_service.send_password_reset(recipient, display_name, raw_token, expires_at, settings=settings)
    except (EmailConfigurationError, EmailDeliveryError) as exc:
        # The public response is deliberately identical for known/unknown accounts. Never log address/token/URL.
        logger.error("Self-service password-reset email was not delivered (error_type=%s).", type(exc).__name__)


def _role_scope_is_assignable(role_scopes, authz) -> bool:
    """A manager may assign a role only when their own scopes cover every scope on that role."""
    return all(any(
        (actor_scope.building_id is None or actor_scope.building_id == role_scope["building_id"])
        and (actor_scope.system_type_code is None or
             actor_scope.system_type_code == role_scope["system_type_code"])
        for actor_scope in authz.scopes
    ) for role_scope in role_scopes)


def _public_token_action(body: AccountTokenRequest, request: Request, purpose: str, *, rate_checked: bool = False):
    if not rate_checked:
        wait = account_token_rate_limiter.retry_after(_client_ip(request) or "unknown")
        if wait is not None:
            return _error(429, "AUTH_RATE_LIMITED", "Too many account-link attempts. Try again shortly.", wait)
    if not account_tokens.valid_token_shape(body.token):
        return _error(400, "ACCOUNT_TOKEN_INVALID", "This link is invalid or no longer available.")
    conn = None
    try:
        conn = default_connection()
        with conn.cursor() as cur:
            account_tokens.accept(cur, raw_token=body.token, password=body.password, purpose=purpose,
                                  source_ip=_client_ip(request))
        conn.commit()
        return {"status": "completed"}
    except account_tokens.AccountTokenError as exc:
        if conn is not None:
            conn.rollback()
        return _account_error(exc)
    except AuthBackendUnavailable:
        return _error(503, "AUTH_UNAVAILABLE", "The account service is unavailable. Try again shortly.")
    except Exception as exc:
        if conn is not None:
            conn.rollback()
        if isinstance(exc, db_error_types()):
            logger.warning("account token action: database error: %s", type(exc).__name__)
            return _error(503, "AUTH_UNAVAILABLE", "The account service is unavailable. Try again shortly.")
        raise
    finally:
        if conn is not None:
            conn.close()


@router.get("/accept-invite", include_in_schema=False)
@router.get("/accept-invitation", include_in_schema=False)
@router.get("/reset-password", include_in_schema=False)
def account_token_page():
    from pathlib import Path
    page = Path(__file__).resolve().parents[1] / "dashboard" / "static" / "account-token.html"
    return HTMLResponse(page.read_text(encoding="utf-8"), headers={"Referrer-Policy": "no-referrer"})


async def _public_account_token_request(request: Request, purpose: str):
    wait = account_token_rate_limiter.retry_after(_client_ip(request) or "unknown")
    if wait is not None:
        return _error(429, "AUTH_RATE_LIMITED", "Too many account-link attempts. Try again shortly.", wait)
    try:
        if int(request.headers.get("content-length") or 0) > MAX_BODY_BYTES:
            return _error(413, "AUTH_REQUEST_TOO_LARGE", "The account request is too large.")
    except ValueError:
        return _error(400, "AUTH_REQUEST_INVALID", "The account request is invalid.")
    raw = await request.body()
    if len(raw) > MAX_BODY_BYTES:
        return _error(413, "AUTH_REQUEST_TOO_LARGE", "The account request is too large.")
    try:
        payload = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        return _error(400, "AUTH_REQUEST_INVALID", "The account request is invalid.")
    if not isinstance(payload, dict):
        return _error(400, "AUTH_REQUEST_INVALID", "The account request is invalid.")
    body = AccountTokenRequest(token=payload.get("token"), password=payload.get("password"))
    return _public_token_action(body, request, purpose, rate_checked=True)


@router.post("/auth/accept-invite")
async def accept_invite(request: Request):
    return await _public_account_token_request(request, "invite")


@router.post("/auth/reset-password")
async def accept_password_reset(request: Request):
    return await _public_account_token_request(request, "password_reset")


@router.post("/auth/forgot-password")
async def forgot_password(request: Request, background_tasks: BackgroundTasks):
    wait = account_token_rate_limiter.retry_after(_client_ip(request) or "unknown")
    if wait is not None:
        return _error(429, "AUTH_RATE_LIMITED", "Too many account-link attempts. Try again shortly.", wait)
    try:
        if int(request.headers.get("content-length") or 0) > MAX_BODY_BYTES:
            return _error(413, "AUTH_REQUEST_TOO_LARGE", "The account request is too large.")
    except ValueError:
        return _error(400, "AUTH_REQUEST_INVALID", "The account request is invalid.")
    raw = await request.body()
    if len(raw) > MAX_BODY_BYTES:
        return _error(413, "AUTH_REQUEST_TOO_LARGE", "The account request is too large.")
    try:
        payload = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        return _error(400, "AUTH_REQUEST_INVALID", "The account request is invalid.")
    if not isinstance(payload, dict):
        return _error(400, "AUTH_REQUEST_INVALID", "The account request is invalid.")

    # Validate mail configuration before looking up an address, so missing settings do not reveal account state.
    try:
        settings = email_service.settings()
    except EmailConfigurationError as exc:
        return _email_error_response(exc)

    email = payload.get("email")
    if not isinstance(email, str):
        return JSONResponse(status_code=202, content=_FORGOT_PASSWORD_RESPONSE)
    email = email.strip().lower()
    if len(email) > 254 or not _EMAIL_RE.fullmatch(email):
        return JSONResponse(status_code=202, content=_FORGOT_PASSWORD_RESPONSE)

    conn = None
    issued = None
    recipient = display_name = None
    try:
        conn = default_connection()
        with conn.cursor() as cur:
            cur.execute("""SELECT user_id,email,display_name,status,auth_provider,password_hash,expires_at
                             FROM users WHERE email=%s FOR UPDATE""", (email,))
            user = cur.fetchone()
            now = datetime.now(timezone.utc)
            eligible = bool(user and user["status"] == "active" and user["auth_provider"] == "local"
                            and user["password_hash"]
                            and (user["expires_at"] is None or user["expires_at"] > now))
            if eligible:
                issued = account_tokens.issue(cur, user_id=user["user_id"], purpose="password_reset",
                                              created_by=None, now=now)
                _token_audit(cur, actor_id=None, actor_email=None, action="auth.password_reset_requested",
                             user_id=user["user_id"], detail={"method": "self_service"},
                             source_ip=_client_ip(request))
                recipient, display_name = user["email"], user["display_name"]
        conn.commit()
    except AuthBackendUnavailable:
        if conn is not None:
            conn.rollback()
        return _error(503, "AUTH_UNAVAILABLE", "The account service is unavailable. Try again shortly.")
    except Exception as exc:
        if conn is not None:
            conn.rollback()
        if isinstance(exc, db_error_types()):
            logger.warning("password reset request: database error type=%s", type(exc).__name__)
            return _error(503, "AUTH_UNAVAILABLE", "The account service is unavailable. Try again shortly.")
        raise
    finally:
        if conn is not None:
            conn.close()

    if issued is not None:
        background_tasks.add_task(_email_reset_in_background, recipient, display_name,
                                  issued.raw_token, issued.expires_at, settings)
    return JSONResponse(status_code=202, content=_FORGOT_PASSWORD_RESPONSE)


@router.post("/admin/users/invitations")
def create_invitation(body: InviteRequest, request: Request):
    actor = _actor(request)
    if actor is None:
        return _error(403, "AUTH_FORBIDDEN", "This account cannot manage users.")
    principal, authz = actor
    email = body.email.strip().lower()
    display_name = body.display_name.strip()
    role_names = list(dict.fromkeys(name.strip().lower() for name in body.roles if name.strip()))
    if len(email) > 254 or not _EMAIL_RE.fullmatch(email) or not display_name or not role_names:
        return _error(422, "ACCOUNT_INVITE_INVALID", "Email, display name, and at least one role are required.")
    conn = None
    try:
        conn = default_connection()
        with conn.cursor() as cur:
            cur.execute("SELECT user_id,status FROM users WHERE email=%s FOR UPDATE", (email,))
            existing = cur.fetchone()
            if existing:
                code = "ACCOUNT_ALREADY_ACTIVE" if existing["status"] == "active" else "ACCOUNT_ALREADY_EXISTS"
                conn.rollback()
                return _error(409, code, "This email already belongs to an account; use the appropriate account action.")
            cur.execute("""SELECT r.role_id,r.name,COALESCE(array_agg(DISTINCT rp.permission_code)
                                  FILTER (WHERE rp.permission_code IS NOT NULL),'{}') AS permissions
                             FROM roles r LEFT JOIN role_permissions rp USING(role_id)
                            WHERE lower(r.name)=ANY(%s) GROUP BY r.role_id,r.name ORDER BY r.role_id""",
                        (role_names,))
            roles = cur.fetchall()
            if len(roles) != len(role_names):
                raise account_tokens.AccountTokenError("ACCOUNT_ROLE_UNKNOWN", "One or more selected roles do not exist.", 422)
            granted = set(authz.permissions)
            if "*" not in granted and any(not set(role["permissions"]).issubset(granted) for role in roles):
                raise account_tokens.AccountTokenError("ACCOUNT_ROLE_ESCALATION", "You cannot assign permissions you do not hold.", 403)
            for role in roles:
                cur.execute("SELECT building_id,system_type_code FROM role_scopes WHERE role_id=%s",
                            (role["role_id"],))
                scopes = cur.fetchall()
                if scopes and not _role_scope_is_assignable(scopes, authz):
                    raise account_tokens.AccountTokenError(
                        "ACCOUNT_ROLE_SCOPE_ESCALATION",
                        "You cannot assign a role with building or system scopes you do not hold.", 403)
            cur.execute("""INSERT INTO users(email,display_name,password_hash,auth_provider,status,created_by)
                           VALUES (%s,%s,NULL,'local','pending',%s) RETURNING user_id""",
                        (email, display_name, principal.user_id))
            user_id = cur.fetchone()["user_id"]
            for role in roles:
                cur.execute("INSERT INTO user_roles(user_id,role_id,assigned_by) VALUES (%s,%s,%s)",
                            (user_id, role["role_id"], principal.user_id))
            issued = account_tokens.issue(cur, user_id=user_id, purpose="invite", created_by=principal.user_id,
                                          expires_at=body.expires_at)
            _token_audit(cur, actor_id=principal.user_id, actor_email=principal.email,
                         action="auth.invite_created", user_id=user_id,
                         detail={"roles": [role["name"] for role in roles], "expires_at": issued.expires_at.isoformat()},
                         source_ip=_client_ip(request))
        conn.commit()
        conn.close()
        conn = None
        try:
            email_service.send_invitation(email, display_name, issued.raw_token, issued.expires_at)
        except (EmailConfigurationError, EmailDeliveryError) as exc:
            return _email_error_response(exc)
        return {"user_id": user_id, "status": "pending", "invite_url": _link("/accept-invite", issued.raw_token),
                "expires_at": issued.expires_at.isoformat(), "email_status": "sent"}
    except account_tokens.AccountTokenError as exc:
        if conn is not None:
            conn.rollback()
        return _account_error(exc)
    except Exception as exc:
        if conn is not None:
            conn.rollback()
        if getattr(exc, "sqlstate", None) == "23505" or getattr(exc, "pgcode", None) == "23505":
            return _error(409, "ACCOUNT_ALREADY_EXISTS", "This email already belongs to an account.")
        raise
    finally:
        if conn is not None:
            conn.close()


@router.post("/admin/users/{user_id}/invitation/resend")
def resend_invitation(user_id: int, request: Request):
    return _issue_admin_token(user_id, request, purpose="invite", action="auth.invite_resent")


@router.delete("/admin/users/{user_id}/invitation")
def revoke_invitation(user_id: int, request: Request):
    actor = _actor(request)
    if actor is None:
        return _error(403, "AUTH_FORBIDDEN", "This account cannot manage users.")
    principal, _ = actor
    conn = None
    try:
        conn = default_connection()
        with conn.cursor() as cur:
            cur.execute("""UPDATE account_tokens SET revoked_at=now()
                             WHERE user_id=%s AND purpose='invite' AND used_at IS NULL AND revoked_at IS NULL
                             RETURNING account_token_id""", (user_id,))
            changed = bool(cur.fetchone())
            _token_audit(cur, actor_id=principal.user_id, actor_email=principal.email,
                         action="auth.invite_revoked", user_id=user_id, detail={"found": changed},
                         source_ip=_client_ip(request))
        conn.commit()
        if not changed:
            return _error(404, "ACCOUNT_INVITE_NOT_FOUND", "No active invitation was found.")
        return {"status": "revoked"}
    finally:
        if conn is not None:
            conn.close()


@router.post("/admin/users/{user_id}/password-reset")
def create_password_reset(user_id: int, request: Request):
    return _issue_admin_token(user_id, request, purpose="password_reset", action="auth.password_reset_link_created")


def _issue_admin_token(user_id: int, request: Request, *, purpose: str, action: str):
    actor = _actor(request)
    if actor is None:
        return _error(403, "AUTH_FORBIDDEN", "This account cannot manage users.")
    principal, authz = actor
    conn = None
    try:
        conn = default_connection()
        with conn.cursor() as cur:
            cur.execute("SELECT user_id,email,display_name,status FROM users WHERE user_id=%s FOR UPDATE", (user_id,))
            user = cur.fetchone()
            expected_status = "pending" if purpose == "invite" else "active"
            if user is None or user["status"] != expected_status:
                raise account_tokens.AccountTokenError("ACCOUNT_TOKEN_TARGET_INVALID", "The target account is unavailable.", 404)
            if not rbac.target_within_actor(cur, user_id, authz):
                raise account_tokens.AccountTokenError(
                    "USER_TARGET_PRIVILEGED",
                    "You cannot manage an account with permissions or scopes you do not hold.", 403)
            issued = account_tokens.issue(cur, user_id=user_id, purpose=purpose, created_by=principal.user_id)
            _token_audit(cur, actor_id=principal.user_id, actor_email=principal.email, action=action,
                         user_id=user_id, detail={"expires_at": issued.expires_at.isoformat()},
                         source_ip=_client_ip(request))
        conn.commit()
        conn.close()
        conn = None
        try:
            if purpose == "invite":
                email_service.send_invitation(user["email"], user.get("display_name", ""),
                                              issued.raw_token, issued.expires_at)
            else:
                email_service.send_password_reset(user["email"], user.get("display_name", ""),
                                                  issued.raw_token, issued.expires_at)
        except (EmailConfigurationError, EmailDeliveryError) as exc:
            return _email_error_response(exc)
        page = "/accept-invite" if purpose == "invite" else "/reset-password"
        return {"user_id": user_id, "status": user["status"], "url": _link(page, issued.raw_token),
                "expires_at": issued.expires_at.isoformat(), "email_status": "sent"}
    except account_tokens.AccountTokenError as exc:
        if conn is not None:
            conn.rollback()
        return _account_error(exc)
    finally:
        if conn is not None:
            conn.close()


@router.post("/auth/login", dependencies=[])
def login(body: LoginRequest, request: Request):
    try:
        too_large = int(request.headers.get("content-length") or 0) > MAX_BODY_BYTES
    except ValueError:
        too_large = True
    if too_large:
        return _error(413, "AUTH_REQUEST_TOO_LARGE", "The sign-in request is too large.")
    ip = _client_ip(request)
    wait = login_rate_limiter.retry_after(ip or "unknown")
    if wait is not None:
        return _error(429, "AUTH_RATE_LIMITED", "Too many sign-in attempts. Try again shortly.", wait)

    conn = None
    try:
        conn = default_connection()
        with conn.cursor() as cur:
            outcome = auth_service.login(cur, email=body.email, password=body.password, source_ip=ip,
                                         user_agent=request.headers.get("user-agent"))
        conn.commit()  # failures commit too: the failure counter, the lock and the audit row must persist
    except AuthBackendUnavailable:
        return _error(503, "AUTH_UNAVAILABLE", "The sign-in service cannot reach its database. Try again shortly.")
    except Exception as exc:
        if isinstance(exc, db_error_types()):
            logger.warning("login: database error: %s", type(exc).__name__)
            return _error(503, "AUTH_UNAVAILABLE", "The sign-in service cannot reach its database. Try again shortly.")
        raise
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    if not outcome.ok:
        return _error(_STATUS.get(outcome.code, 401), outcome.code, _message(outcome.code, outcome.retry_after),
                      outcome.retry_after if outcome.code == auth_service.ACCOUNT_LOCKED else None)

    principal = outcome.principal
    response = JSONResponse({
        "status": "authenticated",
        "user": {"user_id": principal.user_id, "email": principal.email, "display_name": principal.display_name},
        "expires_at": outcome.expires_at.isoformat(),
    })
    lifetime = int((outcome.expires_at - datetime.now(timezone.utc)).total_seconds())
    response.set_cookie(SESSION_COOKIE, outcome.token, max_age=max(1, lifetime), httponly=True,
                        secure=_cookie_secure(), samesite="strict", path="/")
    return response


@router.get("/auth/me")
def me(request: Request):
    """Who the server thinks is calling. The HTTP middleware already rejected anonymous callers."""
    principal = getattr(request.state, "principal", None)
    if principal is None:  # only when ANZMA_AUTH_DISABLED turns the middleware off
        return {"kind": "anonymous", "auth_disabled": True}
    authz = getattr(request.state, "authorization", None)
    user = {"user_id": principal.user_id, "email": principal.email,
            "display_name": principal.display_name}
    return {"kind": principal.kind, "user_id": principal.user_id, "email": principal.email,
            "display_name": principal.display_name, "user": user,
            "roles": list(authz.role_names) if authz is not None else [],
            "effective": {
                "permissions": sorted(authz.permissions) if authz is not None else [],
                "scopes": ([{"building_id": scope.building_id,
                             "system_type_code": scope.system_type_code}
                            for scope in authz.scopes] if authz is not None else []),
            }}


def revoke_cookie_session(token: str | None, request: Request | None = None) -> bool:
    """Best-effort server-side sign-out. Never raises: the caller clears the cookie regardless."""
    if not auth_service.looks_like_session_token(token):
        return False
    conn = None
    try:
        conn = default_connection()
        with conn.cursor() as cur:
            revoked = auth_service.revoke_session(cur, token, source_ip=_client_ip(request) if request else None)
        conn.commit()
        return revoked
    except Exception as exc:
        logger.warning("logout: could not revoke the session on the server: %s", type(exc).__name__)
        return False
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


@router.post("/auth/session", dependencies=[])
def create_user_session(request: Request, authorization: str | None = Header(default=None)):
    """Exchange an already authenticated user session for its browser cookie; service tokens are not user logins."""
    if not authorization:
        return JSONResponse(status_code=401, content={"detail": {"code": "AUTH_MISSING",
            "message": "Bearer credentials are required."}}, headers={"WWW-Authenticate": "Bearer"})
    token = token_from_authorization(authorization)
    principal = resolve_principal(token)
    if principal is None:
        return JSONResponse(status_code=401, content={"detail": {"code": "AUTH_INVALID",
            "message": "Bearer credentials are invalid."}}, headers={"WWW-Authenticate": "Bearer"})
    if principal.kind != "user":
        return JSONResponse(status_code=403, content={"detail": {"code": "AUTH_USER_LOGIN_REQUIRED",
            "message": "Use a user account to create a browser session."}})
    response = JSONResponse({"status": "authenticated"})
    response.set_cookie("anzma_session", token,
                        max_age=auth_service.AuthSettings.from_env().session_hours * 60 * 60, httponly=True,
                        secure=_cookie_secure(),
                        samesite="strict", path="/")
    return response


@router.post("/auth/logout", dependencies=[])
def delete_user_session(request: Request):
    """Sign out: revoke the per-user session on the server (best effort) and clear the cookie."""
    revoke_cookie_session(request.cookies.get("anzma_session"), request)
    response = JSONResponse({"status": "logged_out"})
    response.delete_cookie("anzma_session", path="/", httponly=True,
                           secure=_cookie_secure(), samesite="strict")
    return response
