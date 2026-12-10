import os
import json


import asyncio
import logging

import socketio
from app.boxes.config.api import auth_off_warning, load_process_dotenv, validate_security

load_process_dotenv()   # .env first (it cannot set ANZMA_AUTH_DISABLED); modules imported below read the environment

from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.repositories.dashboard_core_pg import (
    DashboardError,
    NoDataError,
)

from app.adapters.database import db_adapter as da
from app.domain import rbac
from app.services import database_api
from app.api import admin_api, auth_api, connector_setup_api, ingestion_api
from app.shell.container import build_container
from app.security import (AuthBackendUnavailable, authenticator, configure_cors, cors_origins_from_env,
                          legacy_token_enabled, resolve_principal, service_route_allowed,
                          socketio_cors_origins, validate_security_configuration,
                          socket_token_from_auth, token_from_authorization)


# Settings are read once here. A forbidden combination (auth off outside ANZMA_ENVIRONMENT=local, production without
# secure cookies or a token) stops the app at import, not only when the server starts.
container = build_container()
SETTINGS = container.settings
validate_security(SETTINGS.auth)


def _warn_if_auth_off() -> None:
    warning = auth_off_warning(SETTINGS.auth)
    if warning:
        logging.getLogger("anzma.config").warning(warning)


_warn_if_auth_off()

# Every route below is registered on `api`; `asgi_app` (bottom of the file) wraps it with Socket.IO for live alerts.
api = FastAPI(title="Anzma Dashboard API")
CORS_ALLOWED_ORIGINS = cors_origins_from_env()
configure_cors(api, CORS_ALLOWED_ORIGINS)
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "dashboard", "static")
logger = logging.getLogger("anzma")
AUTH_DISABLED = SETTINGS.auth.disabled


@api.middleware("http")
async def authenticate_user_api(request: Request, call_next):
    """Protect every operational REST route; keep liveness, UI assets and ingestion auth separate."""
    if AUTH_DISABLED:
        return await call_next(request)
    path = request.url.path
    public = path in {"/", "/dashboard", "/health", "/ready", "/auth/session", "/auth/login", "/auth/logout",
                      "/auth/accept-invite", "/auth/reset-password", "/auth/forgot-password",
                      "/accept-invite", "/accept-invitation", "/reset-password",
                      "/docs", "/redoc", "/openapi.json"} or path.startswith("/static/")
    is_ingestion = path.startswith("/api/v1/ingest/")
    if not public and not is_ingestion:
        authorization = request.headers.get("authorization")
        token = token_from_authorization(authorization) or request.cookies.get("anzma_session")
        if not authorization and not token:
            return JSONResponse(status_code=401, content={"detail": {"code": "AUTH_MISSING",
                "message": "Bearer credentials are required."}}, headers={"WWW-Authenticate": "Bearer"})
        try:
            principal = resolve_principal(token, authenticator)
        except AuthBackendUnavailable:
            return JSONResponse(status_code=503, content={"detail": {"code": "AUTH_UNAVAILABLE",
                "message": "The sign-in service cannot reach its database. Try again shortly."}})
        if principal is None:
            return JSONResponse(status_code=401, content={"detail": {"code": "AUTH_INVALID",
                "message": "Bearer credentials are invalid."}}, headers={"WWW-Authenticate": "Bearer"})
        request.state.principal = principal
        if principal.kind == "service" and not service_route_allowed(request.method, path):
            return JSONResponse(status_code=403, content={"detail": {"code": "SERVICE_AUTH_NOT_ALLOWED",
                "message": "This service credential cannot access user-scoped API data."}})
        if principal.kind == "user":
            denied = None
            hidden_resource = False
            permission = rbac.route_permission(request.method, path)
            authz = None
            try:
                with da.connect() as auth_conn:
                    with auth_conn.cursor() as cur:
                        authz = rbac.load_authorization(cur, principal.user_id)
                        permission_override = None
                        if path.endswith("/status") and request.method == "POST":
                            try:
                                status_body = await request.json()
                            except Exception:
                                status_body = {}
                            status_value = status_body.get("status", "") if isinstance(status_body, dict) else ""
                            permission_override = ("incidents.resolve" if str(status_value).lower()
                                                   == "resolved" else "incidents.ack")
                        denied = rbac.permission_denial(authz, request.method, path, permission_override)
                        required_permission = permission_override or (
                            "unmapped" if permission is rbac.UNMAPPED  # sentinel is not JSON-serializable
                            else ",".join(permission) if isinstance(permission, tuple) else permission
                        ) or "identity.authenticated"
                        if denied is None:
                            # From here on, only the scopes of the roles granting this route's
                            # permission count; other roles cannot widen it (review finding H3).
                            route_permissions = ([permission_override] if permission_override else
                                                 list(permission) if isinstance(permission, tuple) else
                                                 [permission] if isinstance(permission, str) else [])
                            if route_permissions:
                                authz = authz.for_permissions(route_permissions)

                        building_kind, building = rbac.requested_building(path, request.query_params)
                        system = rbac.requested_system(path, request.query_params)
                        building_id = None
                        if denied is None and (building or system):
                            if building_kind == "code":
                                cur.execute("SELECT building_id FROM buildings WHERE building_code=%s", (building,))
                                row = cur.fetchone()
                                if row is not None:
                                    building_id = row["building_id"]
                                elif not authz.has_all_buildings:  # same 403 as not-permitted: no existence oracle
                                    denied = "The requested data scope is not available to this account."
                            elif building_kind == "id":
                                try:
                                    building_id = int(building)
                                except ValueError:
                                    denied = "The requested data scope is not available to this account."
                            if denied is None and not authz.allows_scope(building_id, system):
                                denied = "The requested data scope is not available to this account."

                        if denied is None:
                            denied = rbac.scope_filter_error(authz, path, request.query_params, request.method)
                        if (denied is None and rbac.is_collection_path(path) and path != "/dashboard/filters"
                                and not authz.allows_scope(building_id, system)):
                            denied = "The requested data scope is not available to this account."

                        # Write endpoints that accept an asset ID must authorize that stored asset, not trust
                        # a client-supplied building/system label. Analytics likewise receives a trusted scope.
                        if denied is None and request.method == "POST" and path in {
                                "/alerts", "/events", "/api/v1/analytics/execute", "/chat"}:
                            try:
                                payload = await request.json()
                            except Exception:
                                payload = {}
                            if path in {"/alerts", "/events"}:
                                asset_id = payload.get("asset_id") if isinstance(payload, dict) else None
                                cur.execute("""SELECT l.building_id, st.code AS system_code FROM assets a
                                                  JOIN system_types st USING(system_type_id)
                                                  JOIN locations l USING(location_id) WHERE a.asset_id=%s""",
                                            (asset_id,))
                                asset_row = cur.fetchone()
                                if asset_row is None or not authz.allows_scope(asset_row["building_id"], asset_row["system_code"]):
                                    denied = "The requested asset is not available to this account."
                            elif isinstance(payload, dict) and path == "/api/v1/analytics/execute":
                                building_code = payload.get("building_code")
                                analysis = payload.get("analysis")
                                if not authz.has_all_buildings and not building_code:
                                    denied = "Select an authorized building for this analysis."
                                if building_code:
                                    cur.execute("SELECT building_id FROM buildings WHERE building_code=%s", (building_code,))
                                    b_row = cur.fetchone()
                                    # Unknown code: id stays None so restricted users get the same denial as for a
                                    # known building they may not see; all-buildings users reach the tool's own rejection.
                                    analytic_building_id = b_row["building_id"] if b_row else None
                                else:
                                    analytic_building_id = None
                                if (analysis == "doors.after_hours" and not authz.has_all_systems
                                        and "ACCESS_CONTROL" not in authz.system_codes):
                                    denied = "The requested analysis is outside your assigned system scope."
                                elif (analysis == "devices.offline_frequency" and not authz.has_all_systems
                                      and not authz.system_codes.intersection({"NETWORKING", "CCTV"})):
                                    denied = "The requested analysis is outside your assigned system scope."
                                if denied is None and analysis == "doors.after_hours":
                                    if not authz.allows_scope(analytic_building_id, "ACCESS_CONTROL"):
                                        denied = "The requested analysis is outside your assigned data scope."
                                    else:
                                        request.state.rbac_systems = ["ACCESS_CONTROL"]
                                elif denied is None and analysis == "devices.offline_frequency":
                                    request.state.rbac_systems = [s for s in ("NETWORKING", "CCTV")
                                        if authz.allows_scope(analytic_building_id, s)]
                                    if not request.state.rbac_systems:
                                        denied = "The requested analysis is outside your assigned data scope."
                            elif isinstance(payload, dict) and path == "/chat":
                                building_code = payload.get("building_code")
                                chat_building_id = None
                                if building_code:
                                    cur.execute("SELECT building_id FROM buildings WHERE building_code=%s", (building_code,))
                                    b_row = cur.fetchone()
                                    chat_building_id = b_row["building_id"] if b_row else None  # as for analytics above
                                if denied is None:
                                    denied = rbac.chat_scope_error(authz, payload, chat_building_id)
                                    if denied is None:
                                        message = str(payload.get("message") or "").lower()
                                        if any(term in message for term in ("door", "doors", "باب", "أبواب")):
                                            request.state.rbac_systems = ["ACCESS_CONTROL"]
                                        else:
                                            request.state.rbac_systems = [s for s in ("NETWORKING", "CCTV")
                                                if authz.allows_scope(chat_building_id, s)]

                        # Identifier endpoints are checked against the stored asset's building/system before
                        # the handler can disclose whether a record exists.
                        if denied is None:
                            resource = rbac.resource_identifier(path)
                            if resource is not None:
                                kind, ident = resource
                                if kind == "alert":
                                    cur.execute("""SELECT b.building_id, st.code AS system_code
                                                      FROM alerts al JOIN assets a USING(asset_id)
                                                      JOIN system_types st USING(system_type_id)
                                                      JOIN locations l USING(location_id)
                                                      JOIN buildings b USING(building_id)
                                                     WHERE al.alert_id=%s""", (ident,))
                                elif kind == "incident":
                                    cur.execute("""SELECT b.building_id
                                                      FROM incidents i JOIN locations l USING(location_id)
                                                      JOIN buildings b USING(building_id)
                                                     WHERE i.incident_id=%s""", (ident,))
                                    incident_location = cur.fetchone()
                                    location_allowed = bool(
                                        incident_location and authz.allows_building(incident_location["building_id"])
                                    )
                                    cur.execute("""SELECT DISTINCT b.building_id, st.code AS system_code
                                                      FROM incidents i JOIN alerts al USING(incident_id)
                                                      JOIN assets a USING(asset_id) JOIN system_types st USING(system_type_id)
                                                      JOIN locations l ON l.location_id=a.location_id
                                                      JOIN buildings b ON b.building_id=l.building_id
                                                     WHERE i.incident_id=%s""", (ident,))
                                else:
                                    cur.execute("""SELECT l.building_id, st.code AS system_code FROM assets a
                                                      JOIN system_types st USING(system_type_id)
                                                      JOIN locations l USING(location_id) WHERE a.asset_id=%s""", (ident,))
                                rows = cur.fetchall()
                                if (not rows or any(not authz.allows_scope(row["building_id"], row["system_code"])
                                                    for row in rows)
                                        or (kind == "incident" and not location_allowed)):
                                    denied = "The requested record is not available to this account."
                                    hidden_resource = True

                        cur.execute("""INSERT INTO audit_log
                            (actor_user_id, actor_email, action, target_type, target_id, detail, source_ip)
                            VALUES (%s,%s,%s,'api_endpoint',%s,%s::jsonb,%s)""",
                            (principal.user_id, principal.email,
                             "api.access_denied" if denied else "api.access_granted",
                             path[:255], json.dumps({"method": request.method, "permission": required_permission,
                                                     "reason": denied}),
                             request.client.host if request.client else None))
                        auth_conn.commit()
            except Exception as exc:
                logger.warning("authorization lookup/audit unavailable: %s", type(exc).__name__)
                return JSONResponse(status_code=503, content={"detail": {"code": "AUTHZ_UNAVAILABLE",
                    "message": "Authorization could not be verified. Try again shortly."}})
            if denied:
                if hidden_resource:
                    return JSONResponse(status_code=404, content={"detail": {"code": "RESOURCE_NOT_FOUND",
                        "message": "The requested record was not found."}})
                return JSONResponse(status_code=403, content={"detail": {"code": "AUTH_FORBIDDEN",
                    "message": denied}})
            request.state.authorization = authz
    return await call_next(request)

# a lost / unreachable database from either driver, or from the Day 2 adapter, is a 503, never a crash
DB_ERRORS = (*da.OPERATIONAL_ERRORS, da.DatabaseUnavailable)


def _db_unavailable(exc: Exception) -> HTTPException:
    logger.warning("database error: %s", type(exc).__name__)  # driver text can carry credentials
    return HTTPException(status_code=503, detail="Database unavailable")

api.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
api.include_router(auth_api.router)
api.include_router(admin_api.router)


@api.get("/", include_in_schema=False, dependencies=[])
@api.get("/dashboard", include_in_schema=False, dependencies=[])
def dashboard():
    return FileResponse(os.path.join(STATIC_DIR, "dashboard.html"))


@api.get("/setup", include_in_schema=False)
def connector_setup_page():
    return FileResponse(os.path.join(STATIC_DIR, "setup.html"))


def day2_connect():
    """Dict-row connection for Ahmed's Day 2 engine: the Container's operational DB (psycopg2, no connect timeout)."""
    return container.operational_db.connection()


@api.get("/health", dependencies=[])
def health():
    """Liveness only: the process is up. It does not look at the database."""
    return {"status": "ok"}


@api.get("/ready", dependencies=[])
def ready():
    """Readiness: 200 only while the database answers a query, otherwise 503 (no connection details in the reply)."""
    try:
        database_api.check_ready()
    except DB_ERRORS as exc:
        logger.warning("readiness check failed: %s", type(exc).__name__)
        return JSONResponse(status_code=503, content={"status": "not_ready", "database": "down"})
    return {"status": "ready", "database": "up"}


@api.post("/auth/session", dependencies=[])
def create_user_session(request: Request, authorization: str | None = Header(default=None)):
    """Exchange an already authenticated user session for its browser cookie; service tokens are not user logins."""
    if not authorization:
        return JSONResponse(status_code=401, content={"detail": {"code": "AUTH_MISSING",
            "message": "Bearer credentials are required."}}, headers={"WWW-Authenticate": "Bearer"})
    token = token_from_authorization(authorization)
    principal = resolve_principal(token, authenticator)
    if principal is None:
        return JSONResponse(status_code=401, content={"detail": {"code": "AUTH_INVALID",
            "message": "Bearer credentials are invalid."}}, headers={"WWW-Authenticate": "Bearer"})
    if principal.kind != "user":
        return JSONResponse(status_code=403, content={"detail": {"code": "AUTH_USER_LOGIN_REQUIRED",
            "message": "Use a user account to create a browser session."}})
    response = JSONResponse({"status": "authenticated"})
    response.set_cookie("anzma_session", token,
                        max_age=auth_api.auth_service.AuthSettings.from_env().session_hours * 60 * 60, httponly=True,
                        secure=auth_api._cookie_secure(),
                        samesite="strict", path="/")
    return response


@api.post("/auth/logout", dependencies=[])
def delete_user_session(request: Request):
    """Sign out: revoke the per-user session on the server (best effort) and clear the cookie."""
    auth_api.revoke_cookie_session(request.cookies.get("anzma_session"), request)
    response = JSONResponse({"status": "logged_out"})
    response.delete_cookie("anzma_session", path="/", httponly=True,
                           secure=auth_api._cookie_secure(), samesite="strict")
    return response


@api.get("/dashboard/filters")
def dashboard_filters(request: Request):
    try:
        result, pairs = database_api.get_dashboard_filter_options()
        authz = getattr(request.state, "authorization", None)
        if authz is not None:
            result = rbac.restrict_filter_options(result, authz, pairs)
        return result
    except NoDataError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except DB_ERRORS as exc:
        raise _db_unavailable(exc)


@api.get("/dashboard/summary")
def dashboard_summary(
    system_type: str | None = Query(default=None),
    building_id: int | None = Query(default=None),
    start_time: str | None = Query(default=None),
    end_time: str | None = Query(default=None),
):
    try:
        return database_api.get_dashboard_summary(
            system_type=system_type, building_id=building_id,
            start_time=start_time, end_time=end_time)
    except (DashboardError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except NoDataError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except DB_ERRORS as exc:
        raise _db_unavailable(exc)


# ======================================================================================================
# Dashboard page, assistant widget, detection and live alerts
# ======================================================================================================
from app.api import (alert_stream_api, alerts_api, analytics_api, chat_lite, dashboard_builder_api, frontend_api,  # noqa: E402
                     freshness_api)

api.include_router(alerts_api.create_router(container.alerts, container.ingest))
api.include_router(frontend_api.create_router(container.alerts, analytics_use_case=container.analytics))
api.include_router(connector_setup_api.create_router())
api.include_router(freshness_api.create_router(container.alerts))
api.include_router(dashboard_builder_api.create_router(container.operational_db, db_errors=DB_ERRORS))
api.include_router(alert_stream_api.create_router(container.alerts))
api.include_router(analytics_api.create_router(container.analytics, db_errors=DB_ERRORS))
api.include_router(chat_lite.create_router(
    container.operational_db, use_llm_default=SETTINGS.chat.use_llm_default,
    db_errors=DB_ERRORS, model_provider=container.model, analytics_use_case=container.analytics))
api.include_router(ingestion_api.create_router(container.ingest))
api.exception_handler(RequestValidationError)(ingestion_api.request_validation_error)


sio = socketio.AsyncServer(async_mode="asgi", cors_allowed_origins=socketio_cors_origins(CORS_ALLOWED_ORIGINS))
_socket_principals = {}


def _load_socket_user_authorization(principal):
    """Recheck a user's live session and current scopes before delivering each alert batch."""
    if principal is None or principal.kind != "user" or principal.session_id is None:
        return None
    conn = None
    try:
        conn = da.connect()
        with conn.cursor() as cur:
            cur.execute("""SELECT EXISTS (
                             SELECT 1 FROM user_sessions s JOIN users u USING(user_id)
                              WHERE s.session_id=%s AND s.user_id=%s AND s.revoked_at IS NULL
                                AND s.expires_at > now() AND u.status='active'
                                AND (u.expires_at IS NULL OR u.expires_at > now())
                           ) AS live""", (principal.session_id, principal.user_id))
            if not cur.fetchone()["live"]:
                return None
            authorization = rbac.load_authorization(cur, principal.user_id).for_permissions(["alerts.view"])
        conn.commit()
        return authorization if authorization.allows("alerts.view") else None
    finally:
        if conn is not None:
            conn.close()


def _socket_alert_decision(principal, building_id: int, system_code: str) -> str:
    """Return allow, scope, revoke, or unavailable; fail closed for per-user sockets."""
    if AUTH_DISABLED or principal is None:
        return "allow"
    if principal.kind == "service":
        return "revoke"
    try:
        authorization = _load_socket_user_authorization(principal)
    except Exception as exc:
        logger.warning("Socket.IO alert authorization unavailable: %s", type(exc).__name__)
        return "unavailable"
    if authorization is None:
        return "revoke"
    return "allow" if authorization.allows_scope(building_id, system_code) else "scope"


class _SocketSink:
    """What the Alerts box needs to deliver live alerts: the sockets, Identity's per-delivery decision and Socket.IO itself."""
    sockets = _socket_principals

    def decide(self, principal, building_id, system_code):
        return _socket_alert_decision(principal, building_id, system_code)

    async def send(self, sid, alert):
        await sio.emit("new_alert", jsonable_encoder(alert), to=sid)

    async def revoke(self, sid):
        await sio.disconnect(sid)


_sink = _SocketSink()


async def _emit_scoped_alerts(alerts: list[dict], scopes: dict[int, dict]) -> int | None:
    """Deliver each alert only to authenticated user sockets authorized for its stored asset (the box decides)."""
    return await container.alerts.deliver(alerts, scopes, _sink)


@sio.event
async def connect(sid, environ, auth=None):
    """Socket.IO shares the user API bearer token, separately from ingestion keys."""
    if AUTH_DISABLED:
        _socket_principals[sid] = None
        return True
    token = socket_token_from_auth(auth, environ.get("HTTP_COOKIE"))
    try:
        principal = resolve_principal(token, authenticator)
    except AuthBackendUnavailable:
        return False
    if principal is None or principal.kind != "user":
        return False
    if principal.kind == "user":
        try:
            authorization = await asyncio.to_thread(_load_socket_user_authorization, principal)
        except Exception as exc:
            logger.warning("Socket.IO connection authorization unavailable: %s", type(exc).__name__)
            return False
        if authorization is None:
            return False
    _socket_principals[sid] = principal
    return True


@sio.event
async def disconnect(sid):
    _socket_principals.pop(sid, None)


async def _startup():
    validate_security_configuration()
    _warn_if_auth_off()
    container.db.require_password()   # G-42: fail closed at startup too (no connect is made)
    if not AUTH_DISABLED and legacy_token_enabled() and len(container.config.auth().api_token) < 32:
        raise RuntimeError("ANZMA_API_TOKEN must contain at least 32 characters.")
    container.alerts.start_feed(_sink)


async def _shutdown():
    container.alerts.stop_feed()


asgi_app = socketio.ASGIApp(sio, other_asgi_app=api, on_startup=_startup, on_shutdown=_shutdown)
