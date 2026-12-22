"""Estate routes (step 4.10): what Discovery found at the caller's site, read-only. Routes translate requests; the Dashboards box owns the
view and the Discovery box the health rule. Nothing here writes, creates a Core row or touches telemetry.
Authorization (the middleware already refused users without the permission: ``dashboard.view`` for the summary, ``equipment.view`` for the
node list; this module checks again, fail closed): only building-wide
scope rows count (one source feeds several systems). A source outside the caller's buildings is "not found", same body as an unknown one.
The merged tree (``equipment.view``) takes one building code; an unknown, out-of-scope or source-less building gives the same empty answer.
Every ``name``, system, vendor and ``vendor_type`` is untrusted vendor text: show it as text, never as markup. Vendor paths are never returned."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Path, Query, Request

from app.api.route_scope import errors, in_scope, scope
from app.boxes.dashboards.api import DashboardsAPI
from app.boxes.ingestion.api import IngestAPI

SOURCE = Path(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$", description="source_code")
PERMISSION, NODES_PERMISSION = "dashboard.view", "equipment.view"


def create_router(ingest: IngestAPI, dashboards: DashboardsAPI) -> APIRouter:
    router = APIRouter(prefix="/api/v1/estate", tags=["Estate (what automatic discovery found)"])

    @router.get("", summary="Discovery summary of the sources in the caller's buildings")
    def estate(request: Request):
        ids, _ = scope(request, PERMISSION)
        with errors():
            rows = ingest.source_status(building_ids=ids)
            return dashboards.estate_overview([(r["source_code"], r["building_code"]) for r in rows], all_buildings=ids is None)

    @router.get("/tree", summary="One building's merged tree of what its sources list")
    def tree(request: Request, building: str = Query(min_length=1, max_length=64)):
        ids, _ = scope(request, NODES_PERMISSION)
        with errors():
            codes = [r["source_code"] for r in ingest.source_status(building_ids=ids) if r["building_code"] == building]
            return {"building": building, **dashboards.estate_tree(codes, all_buildings=ids is None)}

    @router.get("/{source}/nodes", summary="A flat page of the discovered tree of one source")
    def nodes(request: Request, source: str = SOURCE, kind: Literal["building", "floor", "zone", "equipment", "point", "other"] | None = None,
              limit: int = Query(200, ge=1, le=1000), offset: int = Query(0, ge=0)):
        ids, _ = scope(request, NODES_PERMISSION)
        with errors():
            in_scope(ingest, ids, source)
            return dashboards.estate_nodes(source, kind, limit, offset, all_buildings=ids is None)

    return router
