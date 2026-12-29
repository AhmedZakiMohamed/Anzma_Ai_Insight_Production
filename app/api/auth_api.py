"""Browser sign-in for local accounts: POST /auth/login and GET /auth/me. HTTP edge of the Identity box (step 22d): the handlers parse the
request, call ``IdentityAPI`` and shape the response; the SQL, rate limits, password / token / session logic and audit rows are in the
box (``impl/account_flows.py``). A refusal is ``IdentityRefusal``, mapped to the same JSON by ``auth_middleware.RefusalRoute``.

Sign-out (POST /auth/logout) and the session-cookie exchange (POST /auth/session) were moved here from main.py in step 11.
Passwords are only ever read from the JSON body, never logged, never echoed back. Failures are deliberately generic where a more
specific message would help someone guessing.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Header, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel

from app.api.auth_middleware import RefusalRoute, error_response as _error
from app.api.operational_response_models import (AuthForgotPasswordResponse, AuthLoginResponse, AuthStatusResponse)
from app.api.response_models import (
    AdminAccountLinkResponse, AdminInvitationCreatedResponse, AdminInvitationRevokedResponse, CurrentAnonymousResponse,
    CurrentUserResponse,
)
from app.boxes.identity.api import IdentityAPI

SESSION_COOKIE = "anzma_session"
MAX_BODY_BYTES = 8192


class LoginRequest(BaseModel):
    # Deliberately loose (Any, with empty defaults): pydantic's 422 body echoes the submitted value back in "input",
    # which would send a password back over the wire. auth_service treats a non-string as an empty value instead.
    email: Any = ""
    password: Any = ""


class AccountTokenRequest(BaseModel):
    # Avoid FastAPI validation responses echoing a submitted secret in its "input" field.
    token: Any = None
    password: Any = None


class ChangePasswordRequest(BaseModel):
    # Loose on purpose, as AccountTokenRequest: a validation error must never echo a submitted password back.
    current_password: Any = None
    new_password: Any = None


class InviteRequest(BaseModel):
    email: str
    display_name: str
    roles: list[str]
    expires_at: datetime | None = None


_FORGOT_PASSWORD_RESPONSE = {
    "status": "accepted",
    "message": "If an eligible account exists, the password-reset request has been accepted.",
}


def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _actor(request: Request):
    principal = getattr(request.state, "principal", None)
    authz = getattr(request.state, "authorization", None)
    if principal is None or principal.kind != "user" or authz is None or not authz.allows("users.manage"):
        return None
    return principal, authz


def create_router(identity: IdentityAPI) -> APIRouter:
    router = APIRouter(route_class=RefusalRoute)

    async def _public_account_token_request(request: Request, purpose: str):
        wait = identity.account_link_retry_after(_client_ip(request))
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
        identity.accept_account_token(token=body.token, password=body.password, purpose=purpose,
                                      source_ip=_client_ip(request))
        return {"status": "completed"}

    @router.get("/accept-invite", include_in_schema=False)
    @router.get("/accept-invitation", include_in_schema=False)
    @router.get("/reset-password", include_in_schema=False)
    def account_token_page():
        from pathlib import Path
        page = Path(__file__).resolve().parents[1] / "dashboard" / "static" / "account-token.html"
        return HTMLResponse(page.read_text(encoding="utf-8"), headers={"Referrer-Policy": "no-referrer"})

    @router.post("/auth/accept-invite", response_model=AuthStatusResponse)
    async def accept_invite(request: Request):
        return await _public_account_token_request(request, "invite")

    @router.post("/auth/reset-password", response_model=AuthStatusResponse)
    async def accept_password_reset(request: Request):
        return await _public_account_token_request(request, "password_reset")

    @router.post("/auth/forgot-password", status_code=202, response_model=AuthForgotPasswordResponse)
    async def forgot_password(request: Request, background_tasks: BackgroundTasks):
        wait = identity.account_link_retry_after(_client_ip(request))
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

        mail = identity.request_password_reset(payload.get("email"), _client_ip(request))
        if mail is not None:
            background_tasks.add_task(identity.send_password_reset_email, mail)
        return JSONResponse(status_code=202, content=_FORGOT_PASSWORD_RESPONSE)

    @router.post("/admin/users/invitations", response_model=AdminInvitationCreatedResponse)
    def create_invitation(body: InviteRequest, request: Request):
        actor = _actor(request)
        if actor is None:
            return _error(403, "AUTH_FORBIDDEN", "This account cannot manage users.")
        principal, authz = actor
        return identity.admin_create_invitation(principal, authz, email=body.email, display_name=body.display_name,
                                                roles=body.roles, expires_at=body.expires_at, source_ip=_client_ip(request))

    @router.post("/admin/users/{user_id}/invitation/resend", response_model=AdminAccountLinkResponse)
    def resend_invitation(user_id: int, request: Request):
        return _issue_admin_token(user_id, request, purpose="invite")

    @router.delete("/admin/users/{user_id}/invitation", response_model=AdminInvitationRevokedResponse)
    def revoke_invitation(user_id: int, request: Request):
        actor = _actor(request)
        if actor is None:
            return _error(403, "AUTH_FORBIDDEN", "This account cannot manage users.")
        principal, authz = actor
        return identity.admin_revoke_invitation(principal, authz, user_id, _client_ip(request))

    @router.post("/admin/users/{user_id}/password-reset", response_model=AdminAccountLinkResponse)
    def create_password_reset(user_id: int, request: Request):
        return _issue_admin_token(user_id, request, purpose="password_reset")

    def _issue_admin_token(user_id: int, request: Request, *, purpose: str):
        actor = _actor(request)
        if actor is None:
            return _error(403, "AUTH_FORBIDDEN", "This account cannot manage users.")
        principal, authz = actor
        return identity.admin_issue_account_link(principal, authz, user_id, purpose=purpose, source_ip=_client_ip(request))

    @router.post("/auth/login", dependencies=[], response_model=AuthLoginResponse)
    def login(body: LoginRequest, request: Request):
        try:
            too_large = int(request.headers.get("content-length") or 0) > MAX_BODY_BYTES
        except ValueError:
            too_large = True
        if too_large:
            return _error(413, "AUTH_REQUEST_TOO_LARGE", "The sign-in request is too large.")
        ip = _client_ip(request)
        wait = identity.login_retry_after(ip)
        if wait is not None:
            return _error(429, "AUTH_RATE_LIMITED", "Too many sign-in attempts. Try again shortly.", wait)

        outcome = identity.login(email=body.email, password=body.password, source_ip=ip,
                                 user_agent=request.headers.get("user-agent"))

        principal = outcome.principal
        response = JSONResponse({
            "status": "authenticated",
            "user": {"user_id": principal.user_id, "email": principal.email, "display_name": principal.display_name},
            "expires_at": outcome.expires_at.isoformat(),
        })
        lifetime = int((outcome.expires_at - datetime.now(timezone.utc)).total_seconds())
        response.set_cookie(SESSION_COOKIE, outcome.token, max_age=max(1, lifetime), httponly=True,
                            secure=identity.cookie_secure(), samesite="strict", path="/")
        return response

    @router.get("/auth/me", response_model=CurrentUserResponse | CurrentAnonymousResponse)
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
                                 "building_code": scope.building_code,
                                 "system_type_code": scope.system_type_code}
                                for scope in authz.scopes] if authz is not None else []),
                }}

    @router.post("/auth/change-password", response_model=AuthStatusResponse)
    async def change_password(request: Request):
        """Change the signed-in user's own password and sign out their other sessions. No permission beyond being signed in
        (the middleware resolved the session; a service credential never reaches here). The passwords are only read from the body."""
        principal = getattr(request.state, "principal", None)
        if principal is None or principal.kind != "user":
            return _error(403, "AUTH_FORBIDDEN", "Changing a password needs a signed-in user account.")
        ip = _client_ip(request)
        wait = identity.login_retry_after(ip)   # the same per-address limiter as sign-in
        if wait is not None:
            return _error(429, "AUTH_RATE_LIMITED", "Too many attempts. Try again shortly.", wait)
        try:
            if int(request.headers.get("content-length") or 0) > MAX_BODY_BYTES:
                return _error(413, "AUTH_REQUEST_TOO_LARGE", "The request is too large.")
        except ValueError:
            return _error(400, "AUTH_REQUEST_INVALID", "The request is invalid.")
        raw = await request.body()
        if len(raw) > MAX_BODY_BYTES:
            return _error(413, "AUTH_REQUEST_TOO_LARGE", "The request is too large.")
        try:
            payload = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            return _error(400, "AUTH_REQUEST_INVALID", "The request is invalid.")
        if not isinstance(payload, dict):
            return _error(400, "AUTH_REQUEST_INVALID", "The request is invalid.")
        body = ChangePasswordRequest(current_password=payload.get("current_password"),
                                     new_password=payload.get("new_password"))
        # scrypt is slow: off the event loop, like the sign-in handler (a sync def run by the threadpool)
        await run_in_threadpool(identity.change_password, principal, current_password=body.current_password,
                                new_password=body.new_password, source_ip=ip)
        return {"status": "changed"}

    @router.post("/auth/session", dependencies=[], response_model=AuthStatusResponse)
    def create_user_session(request: Request, authorization: str | None = Header(default=None)):
        """Exchange an already authenticated user session for its browser cookie; service tokens are not user logins."""
        if not authorization:
            return JSONResponse(status_code=401, content={"detail": {"code": "AUTH_MISSING",
                "message": "Bearer credentials are required."}}, headers={"WWW-Authenticate": "Bearer"})
        token = identity.token_from_authorization(authorization)
        principal = identity.resolve_principal(token)
        if principal is None:
            return JSONResponse(status_code=401, content={"detail": {"code": "AUTH_INVALID",
                "message": "Bearer credentials are invalid."}}, headers={"WWW-Authenticate": "Bearer"})
        if principal.kind != "user":
            return JSONResponse(status_code=403, content={"detail": {"code": "AUTH_USER_LOGIN_REQUIRED",
                "message": "Use a user account to create a browser session."}})
        response = JSONResponse({"status": "authenticated"})
        response.set_cookie("anzma_session", token,
                            max_age=identity.session_max_age(), httponly=True,
                            secure=identity.cookie_secure(),
                            samesite="strict", path="/")
        return response

    @router.post("/auth/logout", dependencies=[], response_model=AuthStatusResponse)
    def delete_user_session(request: Request):
        """Sign out: revoke the per-user session on the server (best effort) and clear the cookie."""
        identity.revoke_session(request.cookies.get("anzma_session"), _client_ip(request))
        response = JSONResponse({"status": "logged_out"})
        response.delete_cookie("anzma_session", path="/", httponly=True,
                               secure=identity.cookie_secure(), samesite="strict")
        return response

    return router
