"""Guided BMS connection setup (connection phase only): saved connections, their credentials and bounded connection tests.

The Ingestion box owns every rule and all storage; this router translates requests, applies permission and building scope, and makes the ONE
outbound call: the test is sent to the connector runtime's operator surface (``POST /v1/connection-tests``, the same runtime that runs the
adapters). Core never connects to a building system, the browser never does, and nothing here runs discovery, classification or mapping.

Authorization (the middleware already enforced the permission of each route, see rbac.py): GET = ``sources.view``, create/change/delete =
``sources.manage``, test = ``connectors.test``. The scope is the roles that grant that permission; only building-wide rows count and a
connection with no building needs an all-buildings scope. A connection outside the scope is "not found" (no existence oracle).
Secrets: write-only. They are never in a response, a log line or an error; the runtime call carries the credential in memory for one request.
"""
from __future__ import annotations

import asyncio
import logging
import ssl
from time import monotonic
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Path, Request
from pydantic import BaseModel

from app.boxes.config.api import config_box
from app.boxes.identity.api import IdentityAPI
from app.boxes.ingestion.api import IngestAPI, IngestionError

log = logging.getLogger("anzma.connections")
CONNECTION_ID = Path(pattern=r"^[0-9a-fA-F-]{36}$", description="connection_id")
MAX_BODY_BYTES = 16384
MAX_RUNTIME_RESPONSE_BYTES = 131072
_RUNTIME_DOWN = ("RUNTIME_UNAVAILABLE", "The connector runtime is not reachable. Ask the system administrator to check that it is running.")


# Response models are an allow-list: a field that is not declared here can never be serialised, whatever the box returns.
class StageOut(BaseModel):
    id: str
    status: str
    message: str
    category: str | None = None
    code: str | None = None
    hint: str | None = None
    details: dict[str, Any] = {}
    started_at: str | None = None
    duration_ms: int | None = None


class TestOut(BaseModel):
    test_id: int
    tested_at: str | None = None
    duration_ms: int
    status: str
    ok: bool
    category: str | None = None
    code: str | None = None
    failed_stage: str | None = None
    warnings: list[str] = []
    stages: list[StageOut] = []
    config_version: int


class ConnectionOut(BaseModel):
    connection_id: str
    name: str
    profile_id: str
    adapter_id: str
    protocol: str
    vendor: str | None = None
    product_model: str | None = None
    building_code: str | None = None
    values: dict[str, Any] = {}
    secrets: dict[str, bool] = {}          # which credentials are saved (never their value)
    status: str
    last_tested_at: str | None = None
    last_success_at: str | None = None
    config_version: int
    can_test: bool
    test_blocked: dict[str, Any] | None = None
    last_test: TestOut | None = None
    history: list[TestOut] | None = None
    created_at: str | None = None
    updated_at: str | None = None


class ConnectionList(BaseModel):
    items: list[ConnectionOut]


class Deleted(BaseModel):
    deleted: bool


class ProfileList(BaseModel):
    items: list[dict[str, Any]]
    runtime_configured: bool
    secret_storage_configured: bool


def _denied(message: str = "Your role does not allow this for the selected building.") -> HTTPException:
    return HTTPException(403, detail={"code": "AUTH_FORBIDDEN", "message": message})


def _http(exc: IngestionError) -> HTTPException:
    detail: dict[str, Any] = {"code": exc.code, "message": exc.message}
    fields = getattr(exc, "field_errors", None)
    if fields:
        detail["fields"] = fields
    headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after else None
    return HTTPException(exc.status, detail=detail, headers=headers)


def _scope(request: Request) -> frozenset[int] | None:
    """Building ids the caller may use for THIS route's permission; None = every building. Fails closed."""
    principal = getattr(request.state, "principal", None)
    if principal is None:
        return None            # authentication switched off (local demo): as every other router
    authz = getattr(request.state, "authorization", None)
    if principal.kind != "user" or authz is None:
        raise _denied()
    rows = [s for s in authz.scopes if s.system_type_code is None]
    if any(s.building_id is None for s in rows):
        return None
    if not rows:
        raise _denied()
    return frozenset(s.building_id for s in rows)


def _actor(request: Request) -> dict[str, Any]:
    principal = getattr(request.state, "principal", None)
    return {"user_id": getattr(principal, "user_id", None), "email": getattr(principal, "email", None)}


async def _json_body(request: Request) -> dict[str, Any]:
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > MAX_BODY_BYTES:
            raise HTTPException(413, detail={"code": "REQUEST_TOO_LARGE", "message": "The request exceeds the size limit."})
        raw.extend(chunk)
    try:
        import json
        value = json.loads(bytes(raw).decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        value = None
    if not isinstance(value, dict):
        raise HTTPException(422, detail={"code": "REQUEST_INVALID", "message": "The request body must be a JSON object."})
    return value


def create_router(identity: IdentityAPI, ingest: IngestAPI) -> APIRouter:
    router = APIRouter(prefix="/api/v1/bms-connections", tags=["BMS connections"])

    async def building_for(request: Request, body: dict[str, Any]) -> int | None:
        """The id of the connection's building, checked against the caller's scope; None only for a caller with the all-buildings scope."""
        scope = _scope(request)
        code = body.get("building_code")
        if code in (None, ""):
            if scope is not None:
                raise _denied("Your role is limited to specific buildings: choose a building for this connection.")
            return None
        if not isinstance(code, str) or len(code) > 64:
            raise HTTPException(422, detail={"code": "BUILDING_UNKNOWN", "message": "Choose an existing building."})
        try:
            building_id = await asyncio.to_thread(identity.building_id, code)
        except Exception as exc:    # noqa: BLE001 - the type only
            log.warning("connection building lookup unavailable (%s)", type(exc).__name__)
            raise HTTPException(503, detail={"code": "AUTHZ_UNAVAILABLE", "message": "Authorization could not be verified. Try again shortly."}) from None
        if building_id is None:
            if scope is None:
                raise HTTPException(422, detail={"code": "BUILDING_UNKNOWN", "message": "Choose an existing building."})
            raise _denied()
        if scope is not None and building_id not in scope:
            raise _denied()
        return building_id

    @router.get("/profiles", summary="The implemented connection profiles", response_model=ProfileList)
    def profiles(request: Request):
        _scope(request)
        return {"items": ingest.connection_profiles(), "runtime_configured": bool(config_box().connectors().runtime_url
                                                                                   and config_box().connectors().runtime_token),
                "secret_storage_configured": len(config_box().connectors().encryption_key) >= 32}

    @router.get("", summary="Saved connections in your scope", response_model=ConnectionList)
    async def list_connections(request: Request):
        scope = _scope(request)
        try:
            return {"items": await asyncio.to_thread(ingest.list_connections, building_ids=scope)}
        except IngestionError as exc:
            raise _http(exc) from None

    @router.get("/{connection_id}", summary="One saved connection with its test history", response_model=ConnectionOut)
    async def get_connection(request: Request, connection_id: str = CONNECTION_ID):
        scope = _scope(request)
        try:
            return await asyncio.to_thread(ingest.get_connection, connection_id.lower(), building_ids=scope)
        except IngestionError as exc:
            raise _http(exc) from None

    @router.post("", status_code=201, summary="Save a new connection", response_model=ConnectionOut)
    async def create_connection(request: Request):
        body = await _json_body(request)
        building_id = await building_for(request, body)
        try:
            return await asyncio.to_thread(ingest.create_connection, body, building_id=building_id, actor=_actor(request))
        except IngestionError as exc:
            raise _http(exc) from None

    @router.put("/{connection_id}", summary="Change a saved connection", response_model=ConnectionOut)
    async def update_connection(request: Request, connection_id: str = CONNECTION_ID):
        body = await _json_body(request)
        building_id = await building_for(request, body)
        try:
            return await asyncio.to_thread(ingest.update_connection, connection_id.lower(), body, building_id=building_id,
                                           building_ids=_scope(request), actor=_actor(request))
        except IngestionError as exc:
            raise _http(exc) from None

    @router.delete("/{connection_id}", summary="Delete a saved connection", response_model=Deleted)
    async def delete_connection(request: Request, connection_id: str = CONNECTION_ID):
        scope = _scope(request)
        try:
            await asyncio.to_thread(ingest.delete_connection, connection_id.lower(), building_ids=scope, actor=_actor(request))
        except IngestionError as exc:
            raise _http(exc) from None
        return {"deleted": True}

    @router.post("/{connection_id}/test", summary="Run one bounded connection test through the connector runtime", response_model=ConnectionOut)
    async def test_connection(request: Request, connection_id: str = CONNECTION_ID):
        scope = _scope(request)
        actor = _actor(request)
        connection_id = connection_id.lower()
        settings = config_box().connectors()
        if not settings.runtime_url or not settings.runtime_token:
            raise HTTPException(503, detail={"code": "RUNTIME_NOT_CONFIGURED",
                                             "message": "The connector runtime is not connected to Core. Ask the system administrator to set "
                                                        "ANZMA_RUNTIME_OPERATOR_URL and ANZMA_RUNTIME_OPERATOR_TOKEN."})
        try:
            prepared = await asyncio.to_thread(ingest.prepare_connection_test, connection_id, building_ids=scope)
        except IngestionError as exc:
            raise _http(exc) from None
        try:        # the credential lives in ``prepared`` only until this block ends
            try:
                result = await _ask_runtime(settings, prepared)
            except HTTPException as exc:
                await asyncio.to_thread(ingest.record_connection_test_unavailable, connection_id, actor=actor,
                                        code=str(exc.detail.get("code", "RUNTIME_ERROR")) if isinstance(exc.detail, dict) else "RUNTIME_ERROR")
                raise
            try:
                return await asyncio.to_thread(ingest.record_connection_test, connection_id, prepared, result, actor=actor)
            except IngestionError as exc:
                raise _http(exc) from None
        finally:
            prepared["secrets"] = {}

    return router


async def _ask_runtime(settings, prepared: dict[str, Any]) -> dict[str, Any]:
    payload = {"adapter_id": prepared["adapter_id"], "settings": prepared["settings"], "secrets": prepared["secrets"]}

    async def post() -> tuple[int, bytes]:
        # Always verified (certificate chain AND host name). A private CA is trusted through the configured file; never verify=False.
        context = ssl.create_default_context(cafile=settings.runtime_ca_file or None)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        async with httpx.AsyncClient(follow_redirects=False, trust_env=False, timeout=settings.runtime_timeout_seconds, verify=context) as client:
            async with client.stream("POST", f"{settings.runtime_url}/v1/connection-tests", json=payload,
                                     headers={"Authorization": f"Bearer {settings.runtime_token}"}) as response:
                raw = bytearray()
                async for chunk in response.aiter_bytes():
                    raw.extend(chunk)
                    if len(raw) > MAX_RUNTIME_RESPONSE_BYTES:
                        raise ValueError("runtime response too large")
                return response.status_code, bytes(raw)

    started = monotonic()
    try:
        status, raw = await asyncio.wait_for(post(), settings.runtime_timeout_seconds)
    except Exception as exc:    # noqa: BLE001 - the type only: the text could carry the URL or the credential
        log.warning("connector runtime call failed (%s) after %.1fs", type(exc).__name__, monotonic() - started)
        raise HTTPException(503, detail={"code": _RUNTIME_DOWN[0], "message": _RUNTIME_DOWN[1]}) from None
    try:
        data = httpx.Response(status, content=raw).json()
    except ValueError:
        data = None
    code = ((data or {}).get("detail") or {}).get("code") if isinstance(data, dict) and isinstance(data.get("detail"), dict) else None
    if status == 200 and isinstance(data, dict) and isinstance(data.get("stages"), list) and isinstance(data.get("ok"), bool):
        return data
    if status == 503 and code == "RUNTIME_BUSY":
        raise HTTPException(503, detail={"code": "RUNTIME_BUSY", "message": "The connector runtime is busy with other tests. Try again in a moment."})
    if status in (401, 429):
        log.error("connector runtime refused Core's operator credential (HTTP %s): check ANZMA_RUNTIME_OPERATOR_TOKEN on both sides", status)
        raise HTTPException(503, detail={"code": "RUNTIME_AUTH_FAILED",
                                         "message": "Core is not allowed to use the connector runtime. Ask the system administrator to check the runtime credential."})
    log.warning("connector runtime answered HTTP %s", status)
    raise HTTPException(503, detail={"code": _RUNTIME_DOWN[0], "message": _RUNTIME_DOWN[1]})
