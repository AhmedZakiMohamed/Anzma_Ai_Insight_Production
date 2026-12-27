"""Scope and error helpers shared by the routers that read one source (discovery_api, estate_api): one security rule, one copy.
Moved unchanged out of discovery_api. Fail closed; only building-wide scope rows count, because one source feeds several systems; a source outside
the caller's buildings is "not found" (no existence oracle)."""
from __future__ import annotations

from contextlib import contextmanager

from fastapi import HTTPException, Request

from app.boxes.discovery.api import DiscoveryAPI, DiscoveryError
from app.boxes.ingestion.api import IngestAPI, IngestionError


def denied() -> HTTPException:
    return HTTPException(403, detail={"code": "AUTH_FORBIDDEN", "message": "Your role must allow this action for a whole building."})


def scope(request: Request, permission: str, *, user_needed: bool = False) -> tuple[frozenset[int] | None, int | None]:
    """(building ids the caller may use, None = every building; the caller's user id). Fails closed. With authentication switched off
    (local demo) there is no principal: reads see everything, writes are refused (a decision needs a user id)."""
    principal = getattr(request.state, "principal", None)
    if principal is None:
        if user_needed:
            raise denied()
        return None, None
    authz = getattr(request.state, "authorization", None)
    if principal.kind != "user" or authz is None or not authz.allows(permission):
        raise denied()
    rows = [s for s in authz.for_permissions([permission]).scopes if s.system_type_code is None]
    if any(s.building_id is None for s in rows):
        return None, principal.user_id
    if not rows:
        raise denied()
    return frozenset(s.building_id for s in rows), principal.user_id


@contextmanager
def errors():
    try:
        yield
    except (DiscoveryError, IngestionError) as exc:
        detail = {"code": exc.code, "message": exc.message}
        if getattr(exc, "reason", None):
            detail["reason"] = exc.reason   # 502 DISCOVERY_FAILED: the fixed gateway code
        raise HTTPException(exc.status, detail=detail) from None


def _not_found() -> HTTPException:
    return HTTPException(404, detail={"code": "SOURCE_NOT_FOUND", "message": "The source was not found."})


def in_scope(ingest: IngestAPI, scope_ids, source: str) -> None:
    if not ingest.source_status(building_ids=scope_ids, source_code=source):
        raise _not_found()


def single_building(discovery: DiscoveryAPI, scope_ids, source: str) -> int | None:
    """A caller who does not hold every building reaches a source only while Discovery confirms it holds one building; else the same
    404 as an unknown source. Returns the confirmed run id (None for a caller of every building)."""
    if scope_ids is None:
        return None
    run_id = discovery.single_building_run(source)
    if run_id is None:
        raise _not_found()
    return run_id


@contextmanager
def one_building_view(discovery: DiscoveryAPI, scope_ids, source: str):
    """For reads: checked before (nothing is read for a hidden source) and after (a run that landed in between hides the answer)."""
    before = single_building(discovery, scope_ids, source)
    yield
    if single_building(discovery, scope_ids, source) != before:
        raise _not_found()
