"""The App shell's HTTP side (docs/BLACK_BOX_ARCHITECTURE.md section 5): ``create_app(container)`` builds the FastAPI app with
CORS, the auth middleware, the static UI, one router per box and the Socket.IO live-alert server; ``create_asgi_app`` adds the
lifecycle hooks. Wiring only: the routers hold the request translation, the boxes hold every rule. No state outside the objects
it returns (the socket registry lives on ``api.state.live``)."""
from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timezone

import socketio
from fastapi import FastAPI
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api import (admin_api, alert_stream_api, alerts_api, analytics_api, auth_api, chat_lite, connector_setup_api,
                     bms_connections_api, connector_status_api, dashboard_builder_api, discovery_api, estate_api, frontend_api, freshness_api, ingestion_api,
                     tickets_api, support_api, devices_api)
from app.api.auth_middleware import create_middleware
from app.api.operational_response_models import HealthResponse, ReadyResponse
from app.boxes.config.api import auth_off_warning, validate_security
from app.boxes.db import api as da
from app.boxes.tickets import api as tickets
from app.security import configure_cors, socketio_cors_origins

STATIC_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "dashboard", "static")
# The React console, built by the Dockerfile (or `npm run build` in frontend/). Absent in a plain source checkout.
CONSOLE_DIR = os.path.join(os.path.dirname(STATIC_DIR), os.pardir, os.pardir, "frontend", "dist")


class ConsoleFiles(StaticFiles):
    """The console is one page: any address that is not a file gets index.html, and the page picks the screen."""

    async def get_response(self, path, scope):
        try:
            return await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            if exc.status_code != 404 or os.path.splitext(path)[1]:
                raise
            return await super().get_response("index.html", scope)
logger = logging.getLogger("anzma")
DISCOVERY_TICK_SECONDS = 60   # how often Discovery looks for sources that need an attempt (steps 2b.10 / 2b.11)
TICKET_TICK_SECONDS = 60      # open tickets for new incidents, send ticket emails


def _warn_if_auth_off(settings) -> None:
    warning = auth_off_warning(settings.auth)
    if warning:
        logging.getLogger("anzma.config").warning(warning)


class LiveAlerts:
    """Socket.IO server, the socket registry and the app's lifecycle hooks. It is also what the Alerts box needs to deliver live
    alerts (``sockets``, Identity's per-delivery decision, ``send``, ``revoke``)."""

    def __init__(self, container, cors_origins):
        self.container = container
        self.sockets = {}                   # sid -> principal (None when authentication is off)
        self._discovery_task = None
        self._ticket_task = None
        self.sio = socketio.AsyncServer(async_mode="asgi", cors_allowed_origins=socketio_cors_origins(cors_origins))
        self.sio.on("connect", self.connect)
        self.sio.on("disconnect", self.disconnect)

    def decide(self, principal, building_id, system_code):
        return self.container.identity.alert_delivery_decision(principal, building_id, system_code)

    async def send(self, sid, alert):
        await self.sio.emit("new_alert", jsonable_encoder(alert), to=sid)

    async def revoke(self, sid):
        await self.sio.disconnect(sid)

    async def emit_scoped(self, alerts: list[dict], scopes: dict[int, dict]) -> int | None:
        """Deliver each alert only to authenticated user sockets authorized for its stored asset (the box decides)."""
        return await self.container.alerts.deliver(alerts, scopes, self)

    async def connect(self, sid, environ, auth=None):
        """Socket.IO shares the user API bearer token, separately from ingestion keys."""
        identity = self.container.identity
        if identity.auth_disabled:
            self.sockets[sid] = None
            return True
        principal = await identity.authenticate_socket(auth, environ.get("HTTP_COOKIE"))
        if principal is None:
            return False
        self.sockets[sid] = principal
        return True

    async def disconnect(self, sid):
        self.sockets.pop(sid, None)

    async def startup(self):
        c = self.container
        c.identity.validate_security()
        _warn_if_auth_off(c.settings)
        c.db.require_password()   # G-42: fail closed at startup too (no connect is made)
        c.identity.require_service_token()
        c.alerts.start_feed(self)
        self._ticket_task = asyncio.create_task(self._ticket_loop())
        if c.settings.discovery.runtime_url and c.settings.discovery.source_map:
            self._discovery_task = asyncio.create_task(self._discovery_loop())

    async def _discovery_loop(self):
        """One tick: run every due source (a walk blocks for minutes, so in a worker thread, one source at a time)."""
        while True:
            try:
                await asyncio.to_thread(self.container.discovery.run_due)
            except Exception as exc:
                logger.warning("discovery tick failed: %s", type(exc).__name__)
            await asyncio.sleep(DISCOVERY_TICK_SECONDS)

    async def _ticket_loop(self):
        """One tick in a worker thread (SMTP blocks). Detection is not run here: the alerts feed already does it."""
        while True:
            try:
                await asyncio.to_thread(tickets.tick, self.container.operational_db.connection, datetime.now(timezone.utc),
                                        lambda i: self.container.alerts.set_incident_status(i, "resolved"))
            except Exception as exc:
                logger.warning("ticket tick failed: %s", type(exc).__name__)
            await asyncio.sleep(TICKET_TICK_SECONDS)

    async def shutdown(self):
        self.container.alerts.stop_feed()
        if self._ticket_task is not None:
            self._ticket_task.cancel()
            self._ticket_task = None
        if self._discovery_task is not None:
            self._discovery_task.cancel()
            self._discovery_task = None


def create_app(container) -> FastAPI:
    # A forbidden combination (auth off outside ANZMA_ENVIRONMENT=local, production without secure cookies or a token) stops
    # the app here, at import of app.main, not only when the server starts.
    validate_security(container.settings.auth)
    _warn_if_auth_off(container.settings)
    api = FastAPI(title="Anzma Dashboard API")
    origins = list(container.settings.cors)
    configure_cors(api, origins)
    api.middleware("http")(create_middleware(container.identity))
    # a lost / unreachable database from either driver, or from the Day 2 adapter, is a 503, never a crash
    db_errors = (*da.OPERATIONAL_ERRORS, da.DbUnavailable)

    api.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    if os.path.isfile(os.path.join(CONSOLE_DIR, "index.html")):
        api.mount("/console", ConsoleFiles(directory=CONSOLE_DIR, html=True), name="console")
    api.include_router(auth_api.create_router(container.identity))
    api.include_router(support_api.create_router(container.operational_db))
    api.include_router(admin_api.create_router(container.identity))

    @api.get("/", include_in_schema=False, dependencies=[])
    @api.get("/dashboard", include_in_schema=False, dependencies=[])
    def dashboard():
        return FileResponse(os.path.join(STATIC_DIR, "dashboard.html"))

    @api.get("/setup", include_in_schema=False)
    def connector_setup_page():
        return FileResponse(os.path.join(STATIC_DIR, "setup.html"))

    @api.get("/health", dependencies=[], response_model=HealthResponse)
    def health():
        """Liveness only: the process is up. It does not look at the database."""
        return {"status": "ok"}

    @api.get("/ready", dependencies=[], response_model=ReadyResponse,
             responses={503: {"model": ReadyResponse, "description": "The database does not answer: status not_ready, database down."}})
    def ready():
        """Readiness: 200 only while the database answers a query, otherwise 503 (no connection details in the reply)."""
        try:
            da.check_ready()
        except db_errors as exc:
            logger.warning("readiness check failed: %s", type(exc).__name__)
            return JSONResponse(status_code=503, content={"status": "not_ready", "database": "down"})
        return {"status": "ready", "database": "up"}

    api.include_router(alerts_api.create_router(container.alerts,
                                                open_ticket=tickets_api.open_ticket_lookup(container.operational_db)))
    api.include_router(frontend_api.create_router(container.alerts, container.dashboards))
    api.include_router(connector_setup_api.create_router(container.identity, container.ingest))
    api.include_router(connector_status_api.create_router(container.ingest))
    api.include_router(discovery_api.create_router(container.ingest, container.discovery))
    api.include_router(estate_api.create_router(container.ingest, container.dashboards))
    api.include_router(bms_connections_api.create_router(container.identity, container.ingest))
    api.include_router(freshness_api.create_router(container.alerts))
    api.include_router(dashboard_builder_api.create_router(container.operational_db, db_errors=db_errors))
    api.include_router(alert_stream_api.create_router(container.alerts))
    api.include_router(analytics_api.create_router(container.analytics, db_errors=db_errors))
    api.include_router(chat_lite.create_router(container.chat))
    api.include_router(tickets_api.create_router(container.operational_db))
    api.include_router(tickets_api.create_ticket_router(container.operational_db, container.alerts))
    api.include_router(devices_api.create_router(container.operational_db))
    api.include_router(ingestion_api.create_router(container.ingest))
    api.exception_handler(RequestValidationError)(ingestion_api.request_validation_handler(container.ingest))
    api.state.live = LiveAlerts(container, origins)
    return api


def create_asgi_app(api: FastAPI):
    """The served application: ``api`` wrapped with Socket.IO for live alerts, with the startup / shutdown hooks."""
    live = api.state.live
    return socketio.ASGIApp(live.sio, other_asgi_app=api, on_startup=live.startup, on_shutdown=live.shutdown)
