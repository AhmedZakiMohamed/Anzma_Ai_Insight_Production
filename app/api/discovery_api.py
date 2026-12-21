"""Discovery routes (slice 4): read the tree, gaps and proposals of one source, approve or reject a proposal, start a discovery.
Routes translate requests; the Discovery box owns every rule. Discovery only PROPOSES: no route here creates or changes a Core row.
Authorization (the middleware already refused users without the permission and narrowed the scopes to the roles that grant it; this
module checks again, fail closed): reads need ``sources.view``, decide and discover-now need ``sources.manage`` (the permission that guards
source setup). Only building-wide scope rows count, because one source feeds several systems. A source outside the caller's buildings
is "not found" (no existence oracle). Decide is refused (409 PROPOSAL_NOT_CURRENT) for any proposal that is not in the source's LATEST
classification, so a proposal of another source looks the same as a stale one. The start of a discovery is audited by the middleware's
``api.access_granted`` row (user id, method, path with the source code); a run adds Discovery's own audit line.
Every ``name`` and ``vendor_type`` is untrusted vendor text: show it as text, never as markup. Vendor paths, tokens and the raw snapshot are never returned."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from contextlib import contextmanager
from dataclasses import asdict
from typing import Literal

from fastapi import APIRouter, HTTPException, Path, Query, Request
from pydantic import BaseModel, ConfigDict

from app.boxes.discovery.api import GAP_REASONS, DiscoveryAPI, DiscoveryError
from app.boxes.ingestion.api import IngestAPI, IngestionError

log = logging.getLogger("anzma.discovery.routes")
SOURCE = Path(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$", description="source_code")
LIMIT = Query(200, ge=1, le=1000)
OFFSET = Query(0, ge=0)
VIEW, MANAGE = "sources.view", "sources.manage"
PACE = timedelta(minutes=5)   # the retry wait of the discovery box: a button press never walks the source sooner than the automatic retry would


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approve", "reject"]


def _denied() -> HTTPException:
    return HTTPException(403, detail={"code": "AUTH_FORBIDDEN", "message": "Your role must allow this action for a whole building."})


def _scope(request: Request, permission: str, *, user_needed: bool = False) -> tuple[frozenset[int] | None, int | None]:
    """(building ids the caller may use, None = every building; the caller's user id). Fails closed. With authentication switched off
    (local demo) there is no principal: reads see everything, writes are refused (a decision needs a user id)."""
    principal = getattr(request.state, "principal", None)
    if principal is None:
        if user_needed:
            raise _denied()
        return None, None
    authz = getattr(request.state, "authorization", None)
    if principal.kind != "user" or authz is None or not authz.allows(permission):
        raise _denied()
    rows = [s for s in authz.for_permissions([permission]).scopes if s.system_type_code is None]
    if any(s.building_id is None for s in rows):
        return None, principal.user_id
    if not rows:
        raise _denied()
    return frozenset(s.building_id for s in rows), principal.user_id


@contextmanager
def _errors():
    try:
        yield
    except (DiscoveryError, IngestionError) as exc:
        detail = {"code": exc.code, "message": exc.message}
        if getattr(exc, "reason", None):
            detail["reason"] = exc.reason   # 502 DISCOVERY_FAILED: the fixed gateway code
        raise HTTPException(exc.status, detail=detail) from None


def _in_scope(ingest: IngestAPI, scope, source: str) -> None:
    if not ingest.source_status(building_ids=scope, source_code=source):
        raise HTTPException(404, detail={"code": "SOURCE_NOT_FOUND", "message": "The source was not found."})


def _state(box: DiscoveryAPI, source: str) -> dict:
    """Plain state; the single ``healthy`` rule lives in the gaps route (status ok AND complete run AND classification ok)."""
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
            t = discovery.latest_tree(source, view)
            found = {p.external_id: p for p in _no_classification(discovery, source)}
            cls = _classified(discovery, source)
            current = cls is not None and cls.run_id == t.run.run_id   # proposals made from another discovery run are marked, not hidden
            items = []
            for n in t.nodes[offset:offset + limit]:
                p = found.get(n.external_id)
                node = {k: v for k, v in asdict(n).items() if k != "path"}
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
            out = {"source": source, "discovery": _state(discovery, source), "run": None, "counts": None, "classification": "not_run"}
            try:
                run, nodes = (t := discovery.latest_tree(source)).run, t.nodes   # one read: run, counts and items are the same run
            except DiscoveryError as exc:
                if exc.code != "NO_DISCOVERY_RUN":   # a source that never ran is shown as such, never as healthy
                    raise
                return {**out, "healthy": False, **_page([], limit, offset)}
            reviews = None
            try:
                reviews = len(discovery.proposals(source, "needs_review"))
            except DiscoveryError as exc:
                if exc.code != "NO_CLASSIFICATION":
                    raise
            found = [(n, r) for n in sorted(nodes, key=lambda x: x.external_id) if n.status == "active" for r in n.gap_reasons]   # as the box's gaps()
            counts = {r: sum(x == r for _, x in found) for r in GAP_REASONS}
            if reviews is not None:   # box-wide checks: a failure elsewhere also shows here (never falsely healthy)
                bad = any(not c["ok"] for c in discovery.health()["checks"] if c["name"] in ("classification", "schema"))
                out["classification"] = "degraded" if bad else "ok"
            healthy = out["discovery"]["status"] == "ok" and run.complete and out["classification"] == "ok"
            return {**out, "healthy": healthy, "run": asdict(run), "counts": {**counts, "needs_review": reviews, "missing": run.missing_count},
                    **_page([{"external_id": n.external_id, "name": n.name, "reason": r} for n, r in found], limit, offset)}

    @router.get("/{source}/proposals", summary="Classification proposals of one source")
    def proposals(request: Request, source: str = SOURCE, state: str | None = None, limit: int = LIMIT, offset: int = OFFSET):
        scope, _ = _scope(request, VIEW)
        with _errors():
            _in_scope(ingest, scope, source)
            return {"source": source, **_page([_proposal(p) for p in discovery.proposals(source, state)], limit, offset)}

    @router.post("/{source}/proposals/{proposal_id}/decision", summary="Approve or reject one proposal that needs review")
    def decide(request: Request, body: Decision, source: str = SOURCE, proposal_id: int = Path(ge=1, le=2**63 - 1)):
        scope, user_id = _scope(request, MANAGE, user_needed=True)
        with _errors():
            _in_scope(ingest, scope, source)
            if proposal_id not in {p.proposal_id for p in discovery.proposals(source)}:
                raise DiscoveryError(409, "PROPOSAL_NOT_CURRENT", "The proposal is not part of the latest classification of this source.")
            return _proposal(discovery.decide(proposal_id, body.decision == "approve", user_id))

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
