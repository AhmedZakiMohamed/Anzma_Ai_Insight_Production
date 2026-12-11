import os

import logging

import socketio
from app.boxes.config.api import auth_off_warning, load_process_dotenv, validate_security

load_process_dotenv()   # .env first (it cannot set ANZMA_AUTH_DISABLED); modules imported below read the environment

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.boxes.db import api as da
from app.boxes.dashboards.api import DashboardsInvalid, DashboardsNoData, DashboardsUnavailable
from app.boxes.db import api as database_api
from app.api import admin_api, auth_api, connector_setup_api, ingestion_api
from app.api.auth_middleware import create_middleware
from app.shell.container import build_container
from app.security import configure_cors, cors_origins_from_env, socketio_cors_origins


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


api.middleware("http")(create_middleware(container.identity))

# a lost / unreachable database from either driver, or from the Day 2 adapter, is a 503, never a crash
DB_ERRORS = (*da.OPERATIONAL_ERRORS, da.DbUnavailable)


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


@api.get("/dashboard/filters")
def dashboard_filters(request: Request):
    try:
        return container.dashboards.filter_options(getattr(request.state, "authorization", None))
    except DashboardsNoData as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except DashboardsUnavailable as exc:
        raise _db_unavailable(exc)


@api.get("/dashboard/summary")
def dashboard_summary(
    system_type: str | None = Query(default=None),
    building_id: int | None = Query(default=None),
    start_time: str | None = Query(default=None),
    end_time: str | None = Query(default=None),
):
    try:
        return container.dashboards.summary(
            system_type=system_type, building_id=building_id,
            start_time=start_time, end_time=end_time)
    except (DashboardsInvalid, ValueError) as exc:   # DashboardsNoData is a DashboardsInvalid: 400 here, as before
        raise HTTPException(status_code=400, detail=str(exc))
    except DashboardsUnavailable as exc:
        raise _db_unavailable(exc)


# ======================================================================================================
# Dashboard page, assistant widget, detection and live alerts
# ======================================================================================================
from app.api import (alert_stream_api, alerts_api, analytics_api, chat_lite, dashboard_builder_api, frontend_api,  # noqa: E402
                     freshness_api)

api.include_router(alerts_api.create_router(container.alerts, container.ingest))
api.include_router(frontend_api.create_router(container.alerts, container.dashboards))
api.include_router(connector_setup_api.create_router())
api.include_router(freshness_api.create_router(container.alerts))
api.include_router(dashboard_builder_api.create_router(container.operational_db, db_errors=DB_ERRORS))
api.include_router(alert_stream_api.create_router(container.alerts))
api.include_router(analytics_api.create_router(container.analytics, db_errors=DB_ERRORS))
api.include_router(chat_lite.create_router(container.chat))
api.include_router(ingestion_api.create_router(container.ingest))
api.exception_handler(RequestValidationError)(ingestion_api.request_validation_error)


sio = socketio.AsyncServer(async_mode="asgi", cors_allowed_origins=socketio_cors_origins(CORS_ALLOWED_ORIGINS))
_socket_principals = {}


class _SocketSink:
    """What the Alerts box needs to deliver live alerts: the sockets, Identity's per-delivery decision and Socket.IO itself."""
    sockets = _socket_principals

    def decide(self, principal, building_id, system_code):
        return container.identity.alert_delivery_decision(principal, building_id, system_code)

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
    if container.identity.auth_disabled:
        _socket_principals[sid] = None
        return True
    principal = await container.identity.authenticate_socket(auth, environ.get("HTTP_COOKIE"))
    if principal is None:
        return False
    _socket_principals[sid] = principal
    return True


@sio.event
async def disconnect(sid):
    _socket_principals.pop(sid, None)


async def _startup():
    container.identity.validate_security()
    _warn_if_auth_off()
    container.db.require_password()   # G-42: fail closed at startup too (no connect is made)
    container.identity.require_service_token()
    container.alerts.start_feed(_sink)


async def _shutdown():
    container.alerts.stop_feed()


asgi_app = socketio.ASGIApp(sio, other_asgi_app=api, on_startup=_startup, on_shutdown=_shutdown)
