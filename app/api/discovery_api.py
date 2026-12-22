"""Discovery routes (slice 4): read the tree, gaps and proposals of one source, approve or reject a proposal, start a discovery; place an
item and confirm a safety item (step B; same ``sources.manage`` and one-building rules).
Routes translate requests; the Discovery box owns every rule. Discovery only PROPOSES: no route here creates or changes a Core row.
Authorization (the middleware already refused users without the permission and narrowed the scopes to the roles that grant it; this
module checks again, fail closed): reads need ``sources.view``, decide and discover-now need ``sources.manage`` (the permission that guards
source setup). Only building-wide scope rows count, because one source feeds several systems. A source outside the caller's buildings
is "not found" (no existence oracle). So is, for a caller who does not hold every building, a source Discovery does not confirm as
single-building (unlabelled or multi-building) on tree, gaps, proposals and decide; discover-now stays open (it
returns counts only and is how a source gets classified). Decide is refused (409 PROPOSAL_NOT_CURRENT) for any proposal that is not in the source's LATEST
classification, so a proposal of another source looks the same as a stale one. The start of a discovery is audited by the middleware's
``api.access_granted`` row (user id, method, path with the source code); a run adds Discovery's own audit line.
Every ``name`` and ``vendor_type`` is untrusted vendor text: show it as text, never as markup. Vendor paths, tokens and the raw snapshot are never returned."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from dataclasses import asdict
from typing import Literal

from fastapi import APIRouter, HTTPException, Path, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from app.api.route_scope import errors as _errors, in_scope as _in_scope, one_building_view, scope as _scope, single_building
from app.boxes.discovery.api import GAP_REASONS, DiscoveryAPI, DiscoveryError
from app.boxes.ingestion.api import IngestAPI

log = logging.getLogger("anzma.discovery.routes")
SOURCE = Path(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$", description="source_code")
LIMIT = Query(200, ge=1, le=1000)
OFFSET = Query(0, ge=0)
VIEW, MANAGE = "sources.view", "sources.manage"
PACE = timedelta(minutes=5)   # the retry wait of the discovery box: a button press never walks the source sooner than the automatic retry would


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Placement(BaseModel):
    model_config = ConfigDict(extra="forbid")
    external_id: str = Field(min_length=1, max_length=128)
    parent_source: str | None = Field(None, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
    parent_external_id: str | None = Field(None, min_length=1, max_length=128)
    system: str | None = Field(None, min_length=1, max_length=128)


class SafetyConfirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    external_id: str = Field(min_length=1, max_length=128)


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approve", "reject"]


def _state(box: DiscoveryAPI, source: str) -> dict:
    """Plain state; the single ``healthy`` rule is the box's ``source_health`` (status ok AND complete run)."""
    return asdict(box.discovery_state(source))


def _page(items: list, limit: int, offset: int) -> dict:
    return {"total": len(items), "limit": limit, "offset": offset, "items": items[offset:offset + limit]}


def _proposal(p) -> dict:
    return asdict(p)


def _classified(box: DiscoveryAPI, source: str):
    try:
        return box.latest_classification(source)
    except DiscoveryError as exc:
        if exc.code != "NO_CLASSIFICATION":
            raise
        return None


def _no_classification(box: DiscoveryAPI, source: str, state: str | None = None) -> list:
    try:
        return box.proposals(source, state)
    except DiscoveryError as exc:
        if exc.code != "NO_CLASSIFICATION":
            raise
        return []


def create_router(ingest: IngestAPI, discovery: DiscoveryAPI) -> APIRouter:
    router = APIRouter(prefix="/api/v1/discovery", tags=["Discovery (automatic discovery, guided review)"])

    @router.get("/{source}/tree", summary="Newest discovered tree of one source")
    def tree(request: Request, source: str = SOURCE, view: str = "physical", limit: int = LIMIT, offset: int = OFFSET):
        scope, _ = _scope(request, VIEW)
        with _errors():
            _in_scope(ingest, scope, source)
            with one_building_view(discovery, scope, source):
                t = discovery.latest_tree(source, view)
                found = {p.external_id: p for p in _no_classification(discovery, source)}
                cls = _classified(discovery, source)
                current = cls is not None and cls.run_id == t.run.run_id   # proposals made from another discovery run are marked, not hidden
                items = []
                for n in t.nodes[offset:offset + limit]:
                    p = found.get(n.external_id)
                    node = {k: v for k, v in asdict(n).items() if k not in ("path", "labels")}   # labels: the merged tree route
                    items.append({**node, "proposal": None if p is None else {
                        "proposal_id": p.proposal_id, "kind": p.kind, "confidence": p.confidence, "reason": p.reason, "state": p.state,
                        "safety": p.safety, "current": current}})
                return {"source": source, "view": t.view, "run": asdict(t.run), "discovery": _state(discovery, source),
                        "classification": None if cls is None else {"class_run_id": cls.class_run_id, "run_id": cls.run_id, "current": current},
                        "total": len(t.nodes), "limit": limit, "offset": offset, "items": items}

    @router.get("/{source}/gaps", summary="Gaps and discovery health of one source")
    def gaps(request: Request, source: str = SOURCE, limit: int = LIMIT, offset: int = OFFSET):
        scope, _ = _scope(request, VIEW)
        with _errors():
            _in_scope(ingest, scope, source)
            with one_building_view(discovery, scope, source):
                health = discovery.source_health(source)
                out = {"source": source, "discovery": asdict(health.discovery), "run": None, "counts": None, "classification": health.classification}
                if health.run is None:   # a source that never ran is shown as such, never as healthy
                    return {**out, "healthy": False, **_page([], limit, offset)}
                run, nodes = (t := discovery.latest_tree(source)).run, t.nodes   # one read: run, counts and items are the same run
                reviews = None
                try:
                    reviews = len(discovery.proposals(source, "needs_review"))
                except DiscoveryError as exc:
                    if exc.code != "NO_CLASSIFICATION":
                        raise
                found = [(n, r) for n in sorted(nodes, key=lambda x: x.external_id) if n.status == "active" for r in n.gap_reasons]   # as the box's gaps()
                counts = {r: sum(x == r for _, x in found) for r in GAP_REASONS}
                return {**out, "healthy": health.healthy, "run": asdict(run), "counts": {**counts, "needs_review": reviews, "missing": run.missing_count},
                        **_page([{"external_id": n.external_id, "name": n.name, "reason": r} for n, r in found], limit, offset)}

    @router.get("/{source}/proposals", summary="Classification proposals of one source")
    def proposals(request: Request, source: str = SOURCE, state: str | None = None, limit: int = LIMIT, offset: int = OFFSET):
        scope, _ = _scope(request, VIEW)
        with _errors():
            _in_scope(ingest, scope, source)
            with one_building_view(discovery, scope, source):
                page = _page([_proposal(p) for p in discovery.proposals(source, state)], limit, offset)
                cls = discovery.latest_classification(source)
                return {"source": source, "test_data": cls.test_data, **page}

    @router.post("/{source}/proposals/{proposal_id}/decision", summary="Approve or reject one proposal that needs review")
    def decide(request: Request, body: Decision, source: str = SOURCE, proposal_id: int = Path(ge=1, le=2**63 - 1)):
        scope, user_id = _scope(request, MANAGE, user_needed=True)
        with _errors():
            _in_scope(ingest, scope, source)
            single_building(discovery, scope, source)   # the reply carries node data: same rule as the reads
            if proposal_id not in {p.proposal_id for p in discovery.proposals(source)}:
                raise DiscoveryError(409, "PROPOSAL_NOT_CURRENT", "The proposal is not part of the latest classification of this source.")
            return _proposal(discovery.decide(proposal_id, body.decision == "approve", user_id))

    def _building_sources(scope, source: str) -> dict[str, int | None]:
        """The sources of ``source``'s Core building the caller may see -> the run the one-building rule confirmed (None for a caller
        of every building)."""
        rows = ingest.source_status(building_ids=scope)
        building = next((r.get("building_code") for r in rows if r["source_code"] == source), None)
        codes = [r["source_code"] for r in rows if r.get("building_code") == building]
        if scope is None:
            return dict.fromkeys(codes)
        return {c: run_id for c in codes if (run_id := discovery.single_building_run(c)) is not None}

    @router.post("/{source}/placements", summary="Place one room or device: an existing floor or room, and/or a system")
    def place(request: Request, body: Placement, source: str = SOURCE):
        scope, user_id = _scope(request, MANAGE, user_needed=True)
        with _errors():
            checked = {}
            for code in dict.fromkeys([source, body.parent_source or source]):
                _in_scope(ingest, scope, code)
                checked[code] = single_building(discovery, scope, code)
            site = _building_sources(scope, source)
            return discovery.place_item(source, body.external_id, user_id, site_sources=list(site), parent_source=body.parent_source,
                                        parent_external_id=body.parent_external_id, system=body.system,
                                        confirmed=None if scope is None else {**site, **checked})   # the box re-checks under its lock

    @router.post("/{source}/safety-confirmations", summary="Record that a person checked one safety item")
    def confirm_safety(request: Request, body: SafetyConfirmation, source: str = SOURCE):
        scope, user_id = _scope(request, MANAGE, user_needed=True)
        with _errors():
            _in_scope(ingest, scope, source)
            run_id = single_building(discovery, scope, source)
            return discovery.confirm_safety(source, body.external_id, user_id, confirmed=None if scope is None else {source: run_id})

    @router.post("/{source}/discover-now", summary="Start one discovery of the source now (blocks until it ends)")
    def discover_now(request: Request, source: str = SOURCE):
        scope, user_id = _scope(request, MANAGE, user_needed=True)
        with _errors():
            _in_scope(ingest, scope, source)
            state = discovery.discovery_state(source)
            if state.last_error_code == "AUTH_FAILED":   # a wrong token locks the operator out on the shared loopback: fix the token first
                raise HTTPException(409, detail={"code": "DISCOVERY_AUTH_FAILED", "message": "The discovery credential was refused. Fix it before trying again."})
            wait = state.last_attempt_at and (state.last_attempt_at + PACE - _now()).total_seconds()
            if wait and wait > 0:
                raise HTTPException(429, detail={"code": "DISCOVERY_TOO_SOON", "message": "Discovery of this source ran a moment ago. Try again later."},
                                    headers={"Retry-After": str(int(wait) + 1)})
            log.info("discover-now requested by user %s for source %s", user_id, source)
            run = discovery.discover_now(source)
            return {"source": source, "run": asdict(run), "discovery": _state(discovery, source)}

    return router
