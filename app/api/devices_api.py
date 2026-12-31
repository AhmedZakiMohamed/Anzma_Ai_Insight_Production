"""Device problems routes (docs/plans/specs/device-health/DESIGN.md). Routes translate requests; the Analytics box owns the
device rules and the Tickets box the ticket rules. One request is one transaction, so a ticket and its device link are saved
together. With sign-in switched off (local demo) reads see everything and writes are refused."""
from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import Literal

from fastapi import APIRouter, HTTPException, Path, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from app.boxes.analytics import api as analytics
from app.boxes.db import api as da
from app.boxes.tickets import api as tickets

log = logging.getLogger("anzma.devices.routes")
ASSET_ID = Path(ge=1, le=2**31 - 1)


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["solved", "removed"]
    reason: str = ""


class DeviceTicket(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str
    team_id: int = Field(ge=1, le=2**62)
    priority: str
    notes: str = ""


def _authz(request: Request, *, user_needed: bool = False):
    principal = getattr(request.state, "principal", None)
    authz = getattr(request.state, "authorization", None)
    if principal is None and not user_needed:
        return None
    if principal is None or principal.kind != "user" or authz is None:
        raise HTTPException(403, detail={"code": "AUTH_FORBIDDEN", "message": "Sign in with a user account to do this."})
    return authz


@contextmanager
def _transaction(db):
    conn = None
    try:
        conn = db.connection()
        with conn.cursor() as cur:
            yield cur
        conn.commit()
    except (analytics.DeviceError, tickets.TeamError) as exc:
        conn.rollback()
        raise HTTPException(exc.status, detail={"code": exc.code, "message": exc.message}) from None
    except (*da.OPERATIONAL_ERRORS, da.DbUnavailable) as exc:
        log.warning("device database unavailable: %s", type(exc).__name__)
        raise HTTPException(503, detail={"code": "DEVICES_DATABASE_UNAVAILABLE",
                                         "message": "The database is unavailable."}) from None
    finally:
        if conn is not None:
            conn.close()   # closing drops whatever was not committed


def create_router(db) -> APIRouter:
    """``db``: the DB box's ConnectionProvider."""
    router = APIRouter(prefix="/devices", tags=["Device problems"])

    def visible(cur, authz):
        return lambda ids: tickets.tickets_by_id(cur, ids, authz) if authz else []

    @router.get("/problems", summary="Disconnected and unstable devices, or the ones not reporting")
    def problems(request: Request, view: Literal["problems", "silent"] = "problems",
                 building: str | None = Query(None, max_length=64), system: str | None = Query(None, max_length=64),
                 days: int | None = Query(None, ge=1, le=3650),
                 limit: int = Query(100, ge=1, le=200), offset: int = Query(0, ge=0)):
        authz = _authz(request)
        with _transaction(db) as cur:
            return analytics.device_problems(cur, authz, view=view, building=building, system=system, days=days,
                                             limit=limit, offset=offset, visible_tickets=visible(cur, authz))

    @router.get("/{asset_id}/history", summary="One device: all its disconnections and earlier fixes")
    def history(request: Request, asset_id: int = ASSET_ID):
        authz = _authz(request)
        with _transaction(db) as cur:
            def its_tickets(linked):
                return visible(cur, authz)(linked + da.device_incident_ticket_ids(cur, asset_id))
            return analytics.device_history(cur, authz, asset_id, ticket_ids=its_tickets)

    @router.post("/{asset_id}/review", summary="Mark a device solved, or remove it from the list")
    def review(request: Request, body: Review, asset_id: int = ASSET_ID):
        authz = _authz(request, user_needed=True)
        with _transaction(db) as cur:
            analytics.review_device(cur, authz, asset_id, body.action, body.reason, authz.user_id)
            return {"status": body.action, "asset_id": asset_id}

    @router.post("/{asset_id}/ticket", status_code=201, summary="Open a request ticket for a device")
    def ticket(request: Request, body: DeviceTicket, asset_id: int = ASSET_ID):
        authz = _authz(request, user_needed=True)
        with _transaction(db) as cur:
            device = analytics.device_for_ticket(cur, authz, asset_id)
            ticket_id = tickets.create_request(cur, {
                **body.model_dump(), "building_id": device["building_id"], "system_type_code": device["system_code"],
                "equipment": device["asset_name"][:200]}, authz)
            analytics.link_device_ticket(cur, asset_id, ticket_id, authz.user_id)
            return {"id": ticket_id, "number": tickets.number(ticket_id)}

    return router
