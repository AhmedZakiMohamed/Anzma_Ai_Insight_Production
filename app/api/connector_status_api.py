"""Read-only connector status and mapping review (G2). Routes translate requests; the Ingestion box owns the Source Registry and
every rule. Authorization: the middleware already required ``sources.view`` (rbac policy) and narrowed the scopes to the roles that
grant it; here only building-wide rows (no system restriction) count, because one source feeds several systems. An administrator
sees every building, anyone else only the buildings of their own scope. A source outside that scope is "not found" (no existence
oracle). Saving or approving a mapping is NOT part of this slice. No secret is ever returned (the box never reads one)."""
from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Path, Request

from app.boxes.ingestion.api import IngestAPI, IngestionError

log = logging.getLogger("anzma.connectors.status")
SOURCE = Path(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$", description="source_code")


def _denied() -> HTTPException:
    return HTTPException(403, detail={"code": "AUTH_FORBIDDEN",
                                      "message": "Your role must allow viewing data sources for a whole building."})


def _http(exc: IngestionError) -> HTTPException:
    return HTTPException(exc.status, detail={"code": exc.code, "message": exc.message})


def _building_scope(request: Request) -> frozenset[int] | None:
    """The building ids the caller may see; None = every building. Fails closed: no usable authorization, or no building-wide
    scope = 403. With authentication switched off (local demo) there is no principal and everything is visible."""
    principal = getattr(request.state, "principal", None)
    if principal is None:
        return None
    authz = getattr(request.state, "authorization", None)
    if principal.kind != "user" or authz is None or not authz.allows("sources.view"):
        raise _denied()
    rows = [s for s in authz.scopes if s.system_type_code is None]
    if any(s.building_id is None for s in rows):
        return None
    if not rows:
        raise _denied()
    return frozenset(s.building_id for s in rows)


def create_router(ingest: IngestAPI) -> APIRouter:
    router = APIRouter(prefix="/api/v1/connectors", tags=["Connector status (read-only)"])

    @router.get("", summary="Status of the sources in your scope")
    def list_sources(request: Request):
        scope = _building_scope(request)
        try:
            return {"items": ingest.source_status(building_ids=scope)}
        except IngestionError as exc:
            raise _http(exc) from None

    @router.get("/manifests", summary="Registered adapter manifests")
    def list_manifests(request: Request):
        _building_scope(request)
        try:
            return {"items": ingest.list_manifests()}
        except IngestionError as exc:
            raise _http(exc) from None

    @router.get("/{source}/status", summary="Status of one source")
    def source_status(request: Request, source: str = SOURCE):
        scope = _building_scope(request)
        try:
            rows = ingest.source_status(building_ids=scope, source_code=source)
        except IngestionError as exc:
            raise _http(exc) from None
        if not rows:
            raise HTTPException(404, detail={"code": "SOURCE_NOT_FOUND", "message": "The source was not found."})
        return rows[0]

    @router.get("/{source}/mapping-review", summary="Read-only mapping review of one source")
    def mapping_review(request: Request, source: str = SOURCE, evidence_origin: str = "live_customer_site",
                       status: str = "all", limit: int = 100, offset: int = 0):
        scope = _building_scope(request)
        try:
            return ingest.mapping_review(source, building_ids=scope, evidence_origin=evidence_origin, status=status,
                                         limit=limit, offset=offset)
        except IngestionError as exc:
            raise _http(exc) from None

    return router
