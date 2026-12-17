"""HTTP edge of the Ingestion box: the ingest 1.0 routes (moved from ``app/main.py``, paths and bodies unchanged) and the
legacy ``POST /events`` (moved from alerts_api in G-84; its validators are shared with ``POST /alerts`` in wire_validation.py)."""
import re
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.routing import APIRoute
from fastapi.encoders import jsonable_encoder
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.api.wire_validation import FUTURE_TOLERANCE, as_utc, normalize_severity
from app.boxes.ingestion.api import (EventConflict, EventInvalid, EventUnavailable, IngestAPI, IngestionError,
                                     parse_key_prefix)
from app.boxes.identity.api import token_from_authorization


class EventCreate(BaseModel):
    asset_id: int
    event_type: str                                      # event_types.name, e.g. "door_forced" (any case)
    ts: datetime
    severity: str = "INFO"
    details: dict[str, Any] | None = None

    @field_validator("severity")
    @classmethod
    def _severity(cls, v):
        return normalize_severity(v)

    @field_validator("ts")
    @classmethod
    def _ts(cls, v):
        v = as_utc(v)
        if v > datetime.now(timezone.utc) + FUTURE_TOLERANCE:
            raise ValueError("timestamps in the future are rejected")
        return v


class IngestionConnector(BaseModel):
    model_config = ConfigDict(extra="allow")
    name: str = Field(min_length=1, max_length=64)
    version: str = Field(min_length=1, max_length=32)


class IngestionSource(BaseModel):
    model_config = ConfigDict(extra="allow")
    source_code: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
    connector: IngestionConnector
    connector_status: dict[str, Any] | None = None


class IngestionBatch(BaseModel):
    model_config = ConfigDict(extra="allow")
    contract_version: str
    batch_id: str
    sent_at: str
    source: IngestionSource
    building_code: str
    records: list[Any]
    delivery_mode: str = "LIVE"

    @field_validator("contract_version")
    @classmethod
    def _contract_version(cls, value):
        if not re.fullmatch(r"\d+\.\d+", value):
            raise ValueError("contract_version must use MAJOR.MINOR format")
        return value

    @field_validator("batch_id")
    @classmethod
    def _batch_id(cls, value):
        try:
            return str(UUID(value))
        except (ValueError, TypeError, AttributeError) as exc:
            raise ValueError("batch_id must be a UUID") from exc

    @field_validator("sent_at")
    @classmethod
    def _sent_at_format(cls, value):
        if not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?Z", value):
            raise ValueError("sent_at must be RFC 3339 UTC with a trailing Z")
        return value

    @field_validator("records")
    @classmethod
    def _record_count(cls, value):
        return value


def _error_response(exc: IngestionError):
    headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after is not None else None
    return JSONResponse(status_code=exc.status, content=exc.response(exc.batch_id), headers=headers)


def request_validation_handler(ingest: IngestAPI):
    """Registered by ``app/shell/app.py`` for the whole app: ingest routes get the ingest 1.0 error envelope, every other
    route the FastAPI default. The 422 field path is shown only after the source key is authenticated (G-76)."""
    async def request_validation_error(request: Request, exc: RequestValidationError):
        if not request.url.path.startswith("/api/v1/ingest/"):
            return await request_validation_exception_handler(request, exc)

        authorization = request.headers.get("authorization")
        if authorization is None:
            return _error_response(IngestionError(401, "AUTH_MISSING", "A source API key is required."))
        token = token_from_authorization(authorization)
        if parse_key_prefix(token) is None:
            return _error_response(IngestionError(401, "AUTH_INVALID", "A valid source API key is required."))
        try:
            await run_in_threadpool(ingest.authenticate_key, authorization)  # blocking DB lookup, off the event loop
        except IngestionError as error:
            return _error_response(error)

        errors = exc.errors()
        location = next((error.get("loc", ()) for error in errors if error.get("loc")), ())
        field_path = ".".join(str(part) for part in location
                               if part not in {"body", "query", "path", "header", "cookie"}) or "request"
        return _error_response(IngestionError(
            422, "SCHEMA_INVALID", f"Request validation failed at field '{field_path}'."))
    return request_validation_error


MAX_BODY = 5 * 1024 * 1024
_TOO_LARGE = {"/api/v1/ingest/batches": "BATCH_TOO_LARGE", "/api/v1/ingest/inventory-snapshots": "SNAPSHOT_TOO_LARGE",
              "/api/v1/ingest/manifests": "MANIFEST_TOO_LARGE"}


# Uses Starlette's private request._body: after any Starlette upgrade re-run tests/unit/test_ingest_body_cap.py.
class BodyCapRoute(APIRoute):
    """Reads the raw body of the two ingest POST routes with a hard 5 MiB cap BEFORE FastAPI parses it (and so before the
    source key is looked up): Content-Length is only a hint, a chunked or lying body is cut off at the cap. The bytes read are
    handed on through Starlette's body cache, so the route's declared body model and OpenAPI document are unchanged."""

    def get_route_handler(self):
        handler = super().get_route_handler()
        code = _TOO_LARGE.get(self.path) if "POST" in (self.methods or ()) else None
        if code is None:
            return handler

        async def capped(request: Request):
            try:
                declared = int(request.headers.get("content-length", "0") or 0)
            except ValueError:
                return JSONResponse(status_code=400, content={"error": {"code": "INVALID_CONTENT_LENGTH",
                                                                           "message": "Content-Length must be an integer.",
                                                                           "retryable": False}})
            too_large = JSONResponse(status_code=413, content=IngestionError(
                413, code, "Request body exceeds 5 MiB.").response())
            if declared > MAX_BODY:
                return too_large
            body = bytearray()
            async for chunk in request.stream():
                body += chunk
                if len(body) > MAX_BODY:
                    return too_large
            request._body = bytes(body)
            return await handler(request)
        return capped


def create_router(ingest: IngestAPI) -> APIRouter:
    router = APIRouter(route_class=BodyCapRoute)

    @router.post("/api/v1/ingest/batches", tags=["Ingestion"], dependencies=[])
    def ingest_batch(body: IngestionBatch, request: Request,
                     authorization: str | None = Header(default=None)):
        """Ingest a canonical batch. Existing POST /events and POST /alerts remain unchanged."""
        batch_id = body.batch_id
        try:
            outcome = ingest.ingest_batch(authorization, body.model_dump(mode="json"), batch_id=batch_id)
        except IngestionError as exc:
            return _error_response(exc)
        headers = {"Idempotent-Replay": "true"} if outcome.replay else {}
        status = 422 if outcome.result["status"] == "REJECTED" else 200
        return JSONResponse(status_code=status, content=jsonable_encoder(outcome.result), headers=headers)

    @router.get("/api/v1/ingest/batches/{batch_id}", tags=["Ingestion"], dependencies=[])
    def get_ingestion_batch(batch_id: str, authorization: str | None = Header(default=None)):
        """Return the recorded per-record outcomes and complete rejection payloads for this source's batch."""
        try:
            return ingest.get_batch(authorization, batch_id)
        except IngestionError as exc:
            return _error_response(exc)

    @router.post("/api/v1/ingest/inventory-snapshots", tags=["Ingestion"], dependencies=[])
    def submit_inventory_snapshot(body: dict[str, Any], request: Request,
                                  authorization: str | None = Header(default=None)):
        """Store one inventory/1.1 snapshot (source key with scope ingest:inventory). 201 stored, 200 replay of the same
        snapshot. The answer states scope, evidence origin, coverage and whether the snapshot became authoritative."""
        try:
            outcome = ingest.submit_inventory_snapshot(authorization, body)
        except IngestionError as exc:
            return _error_response(exc)
        return JSONResponse(status_code=200 if outcome.replay else 201, content=jsonable_encoder(outcome.result),
                            headers={"Idempotent-Replay": "true"} if outcome.replay else {})

    @router.get("/api/v1/ingest/inventory-snapshots/state", tags=["Ingestion"], dependencies=[])
    def inventory_state(authorization: str | None = Header(default=None)):
        """Newest snapshot and authoritative local-server snapshot of this source, per evidence origin (never merged)."""
        try:
            return jsonable_encoder(ingest.inventory_state(authorization))
        except IngestionError as exc:
            return _error_response(exc)

    @router.post("/api/v1/ingest/manifests", tags=["Ingestion"], dependencies=[])
    def register_manifest(body: dict[str, Any], request: Request, authorization: str | None = Header(default=None)):
        """Register one connector-manifest/1.0 (source key with scope ingest:manifest), so Core never reads connector files.
        201 stored, 200 replay of the same manifest, 409 when the same adapter id and version hold different content."""
        try:
            outcome = ingest.register_manifest(authorization, body)
        except IngestionError as exc:
            return _error_response(exc)
        return JSONResponse(status_code=200 if outcome.replay else 201, content=jsonable_encoder(outcome.manifest),
                            headers={"Idempotent-Replay": "true"} if outcome.replay else {})

    @router.post("/events", status_code=201, tags=["Events"])
    def create_event(body: EventCreate):
        """Store one event in event_records. The next detection run (automatic every DETECT_INTERVAL s) can raise alerts from it."""
        try:
            return ingest.create_event(asset_id=body.asset_id, event_type=body.event_type, ts=body.ts,
                                       severity=body.severity, details=body.details)
        except EventInvalid as exc:
            raise HTTPException(422, exc.message)
        except EventConflict as exc:
            raise HTTPException(409, exc.message)
        except EventUnavailable:
            raise HTTPException(status_code=503, detail="Database unavailable")

    return router
