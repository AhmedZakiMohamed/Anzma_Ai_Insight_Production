"""HTTP edge of the Identity box: the middleware that protects every operational REST route (was ``authenticate_user_api`` in
main.py). Moved, not redesigned (step 11): it keeps liveness, UI assets and ingestion auth separate, answers 401/503 for the
credential and maps the box's ``authorize_request`` decision to 403/404. The scope SQL and the audit row are in the box."""
from __future__ import annotations

from fastapi import Request
from fastapi.responses import JSONResponse

from app.boxes.identity.api import AuthBackendUnavailable, AuthorizationUnavailable, IdentityAPI

PUBLIC_PATHS = {"/", "/dashboard", "/health", "/ready", "/auth/session", "/auth/login", "/auth/logout",
                "/auth/accept-invite", "/auth/reset-password", "/auth/forgot-password",
                "/accept-invite", "/accept-invitation", "/reset-password",
                "/docs", "/redoc", "/openapi.json"}


def create_middleware(identity: IdentityAPI):
    async def authenticate_user_api(request: Request, call_next):
        """Protect every operational REST route; keep liveness, UI assets and ingestion auth separate."""
        if identity.auth_disabled:
            return await call_next(request)
        path = request.url.path
        public = path in PUBLIC_PATHS or path.startswith("/static/")
        is_ingestion = path.startswith("/api/v1/ingest/")
        if not public and not is_ingestion:
            authorization = request.headers.get("authorization")
            token = identity.token_from_authorization(authorization) or request.cookies.get("anzma_session")
            if not authorization and not token:
                return JSONResponse(status_code=401, content={"detail": {"code": "AUTH_MISSING",
                    "message": "Bearer credentials are required."}}, headers={"WWW-Authenticate": "Bearer"})
            try:
                principal = identity.resolve_principal(token)
            except AuthBackendUnavailable:
                return JSONResponse(status_code=503, content={"detail": {"code": "AUTH_UNAVAILABLE",
                    "message": "The sign-in service cannot reach its database. Try again shortly."}})
            if principal is None:
                return JSONResponse(status_code=401, content={"detail": {"code": "AUTH_INVALID",
                    "message": "Bearer credentials are invalid."}}, headers={"WWW-Authenticate": "Bearer"})
            request.state.principal = principal
            if principal.kind == "service" and not identity.service_route_allowed(request.method, path):
                return JSONResponse(status_code=403, content={"detail": {"code": "SERVICE_AUTH_NOT_ALLOWED",
                    "message": "This service credential cannot access user-scoped API data."}})
            if principal.kind == "user":
                try:
                    decision = await identity.authorize_request(
                        principal, method=request.method, path=path, query_params=request.query_params,
                        client_ip=request.client.host if request.client else None, read_json=request.json)
                except AuthorizationUnavailable as exc:
                    return JSONResponse(status_code=503, content={"detail": {"code": exc.code, "message": exc.message}})
                if decision.rbac_systems is not None:
                    request.state.rbac_systems = decision.rbac_systems
                if decision.denied:
                    if decision.hidden:
                        return JSONResponse(status_code=404, content={"detail": {"code": "RESOURCE_NOT_FOUND",
                            "message": "The requested record was not found."}})
                    return JSONResponse(status_code=403, content={"detail": {"code": "AUTH_FORBIDDEN",
                        "message": decision.denied}})
                request.state.authorization = decision.authorization
        return await call_next(request)

    return authenticate_user_api
