"""Ticket system routes (teams and tickets). Routes translate requests; the Tickets box owns every rule. One request is one transaction: a refused
role grant leaves no half-saved team. Needs a signed-in user (the middleware checked the route permission and narrowed the scopes;
with authentication switched off there is no user, so these routes refuse)."""
from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Path, Query, Request
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from app.boxes.db.api import INTEGRITY_ERRORS, OPERATIONAL_ERRORS, DbUnavailable
from app.boxes.identity.api import IdentityRefusal
from app.boxes.tickets import api as tickets

log = logging.getLogger("anzma.tickets.routes")
TEAM_ID = Path(ge=1, le=2**62)
TICKET_ID = Path(ge=1, le=2**62)
Id = Annotated[int, Field(ge=1, le=2**62)]


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status, detail={"code": code, "message": message})


class Rule(BaseModel):
    model_config = ConfigDict(extra="forbid")
    building_code: str | None = None
    system_type_code: str | None = None
    min_severity: str
    when: str = "always"


class Slot(BaseModel):
    model_config = ConfigDict(extra="forbid")
    weekday: int = Field(ge=1, le=7)
    working_user_id: Id | None = None
    outside_user_id: Id | None = None


class TeamCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    role_id: Id
    urgent_hours: int
    normal_hours: int
    low_hours: int
    helps_with: str = ""
    members: list[Id] = Field(default_factory=list)
    leader_user_id: Id | None = None
    manager_user_id: Id | None = None
    on_duty_user_id: Id | None = None
    rules: list[Rule] = Field(default_factory=list)
    is_default: bool = False
    notes: str = ""
    escalate_after_hours: int = 0
    schedule: list[Slot] = Field(default_factory=list, max_length=7)


class TeamPatch(BaseModel):
    """Only the fields sent are changed. ``remove_role``: also take the team's role from the people this change removes."""
    model_config = ConfigDict(extra="forbid")
    name: str = ""
    role_id: Id = 1
    urgent_hours: int = 0
    normal_hours: int = 0
    low_hours: int = 0
    helps_with: str = ""
    members: list[Id] = Field(default_factory=list)
    leader_user_id: Id | None = None
    manager_user_id: Id | None = None
    on_duty_user_id: Id | None = None
    rules: list[Rule] = Field(default_factory=list)
    is_default: bool = False
    notes: str = ""
    escalate_after_hours: int = 0
    schedule: list[Slot] = Field(default_factory=list, max_length=7)
    remove_role: bool = False


def _actor(request: Request):
    principal = getattr(request.state, "principal", None)
    authz = getattr(request.state, "authorization", None)
    if principal is None or principal.kind != "user" or authz is None:
        raise _error(403, "AUTH_FORBIDDEN", "Sign in with a user account to use teams.")
    return authz


@contextmanager
def _transaction(db):
    """Also used by the ticket routes, hence the neutral conflict message."""
    conn = None
    try:
        conn = db.connection()
        with conn.cursor() as cur:
            yield cur
        conn.commit()
    except (tickets.TeamError, IdentityRefusal) as exc:
        conn.rollback()
        raise _error(exc.status, exc.code, exc.message) from None
    except INTEGRITY_ERRORS as exc:
        conn.rollback()
        log.warning("team change conflicts: %s", type(exc).__name__)
        raise _error(409, "TEAM_CONFLICT", "The change conflicts with an existing record (for example the same team name).") from None
    except (*OPERATIONAL_ERRORS, DbUnavailable) as exc:
        log.warning("team database unavailable: %s", type(exc).__name__)
        raise _error(503, "TEAMS_DATABASE_UNAVAILABLE", "The database is unavailable.") from None
    finally:
        if conn is not None:
            conn.close()   # closing drops whatever was not committed


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _view(cur, team_id: int, authz) -> dict:
    return next(t for t in tickets.list_teams(cur, authz) if t["team_id"] == team_id)


def create_router(db) -> APIRouter:
    """``db``: the DB box's ConnectionProvider."""
    router = APIRouter(prefix="/teams", tags=["Tickets (teams)"])

    @router.get("", summary="Teams inside the caller's scope, with warnings")
    def list_teams(request: Request, limit: int = Query(100, ge=1, le=200), offset: int = Query(0, ge=0)):
        authz = _actor(request)
        with _transaction(db) as cur:
            items = tickets.list_teams(cur, authz)
            return {"total": len(items), "limit": limit, "offset": offset, "items": items[offset:offset + limit]}

    @router.get("/people", summary="Find an active account by name or email")
    def people(request: Request, q: str = Query(max_length=254)):
        authz = _actor(request)
        with _transaction(db) as cur:
            return {"items": tickets.search_people(cur, q, authz)}

    @router.get("/roles", summary="Role names for the team form's authority field")
    def roles(request: Request):
        authz = _actor(request)
        with _transaction(db) as cur:
            return {"items": tickets.list_roles(cur, authz)}

    @router.get("/coverage", summary="First-time setup: what is done and which buildings and systems have nobody")
    def coverage(request: Request):
        authz = _actor(request)
        with _transaction(db) as cur:
            return tickets.setup_status(cur, authz)

    @router.get("/options", summary="Buildings and systems for the team form's rules")
    def options(request: Request):
        authz = _actor(request)
        with _transaction(db) as cur:
            return tickets.list_options(cur, authz)

    @router.post("", status_code=201, summary="Create a team")
    def create(request: Request, body: TeamCreate):
        authz = _actor(request)
        with _transaction(db) as cur:
            return _view(cur, tickets.save_team(cur, tickets.TeamInput(**body.model_dump()), authz,
                                                source_ip=_ip(request)), authz)

    @router.patch("/{team_id}", summary="Change a team")
    def patch(request: Request, body: TeamPatch, team_id: int = TEAM_ID):
        authz = _actor(request)
        changes = body.model_dump(exclude_unset=True)
        remove_role = changes.pop("remove_role", False)
        with _transaction(db) as cur:
            tickets.update_team(cur, team_id, changes, authz, remove_role=remove_role, source_ip=_ip(request))
            return _view(cur, team_id, authz)

    @router.delete("/{team_id}", summary="Delete a team")
    def delete(request: Request, team_id: int = TEAM_ID, remove_role: bool = False):
        authz = _actor(request)
        with _transaction(db) as cur:
            tickets.delete_team(cur, team_id, authz, remove_role=remove_role, source_ip=_ip(request))
            return {"status": "deleted", "team_id": team_id}

    return router


class RequestCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str
    building_id: Id
    system_type_code: str | None = None
    equipment: str | None = None
    priority: str
    team_id: Id
    notes: str = ""
    assignee_user_id: Id | None = None
    due_at: AwareDatetime | None = None


class Assignment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    owner_user_id: Id
    helper_user_ids: list[Id] = Field(default_factory=list, max_length=200)


class Resolution(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str


class Due(BaseModel):
    model_config = ConfigDict(extra="forbid")
    due_at: AwareDatetime


class HandOver(BaseModel):
    model_config = ConfigDict(extra="forbid")
    owner_user_id: Id
    reason: str


class Move(BaseModel):
    model_config = ConfigDict(extra="forbid")
    team_id: Id
    reason: str


class Confirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    approved: bool
    note: str = ""


class Reopening(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str


class Approval(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    approved: bool
    reason: str   # the solution text the approver saw


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["question", "answer"]
    text: str


def open_ticket_lookup(db):
    """For the incident status route: incident_id -> id of its unresolved ticket, or None."""
    def lookup(incident_id: int) -> int | None:
        with _transaction(db) as cur:
            return tickets.open_incident_ticket(cur, incident_id)
    return lookup


def create_ticket_router(db, alerts) -> APIRouter:
    """``alerts``: the Alerts box, used to resolve a ticket's incident."""
    router = APIRouter(prefix="/tickets", tags=["Tickets"])

    def resolve_incident(incident_id: int) -> None:
        alerts.set_incident_status(incident_id, "resolved")

    def change(request: Request, ticket_id: int, action, *args, **kwargs) -> dict:
        authz = _actor(request)
        with _transaction(db) as cur:
            action(cur, ticket_id, *args, authz, **kwargs)
            return tickets.get_ticket(cur, ticket_id, authz)

    @router.get("", summary="Tickets the caller may see")
    def list_tickets(request: Request, mine: bool = False,
                     status: Literal["new", "in_progress", "waiting", "resolved"] | None = None,
                     incident_id: int | None = Query(None, ge=1, le=2**62),
                     limit: int = Query(100, ge=1, le=200), offset: int = Query(0, ge=0)):
        authz = _actor(request)
        with _transaction(db) as cur:
            return tickets.list_tickets(cur, authz, mine=mine, status=status, incident_id=incident_id,
                                        limit=limit, offset=offset)

    @router.get("/options", summary="Teams, buildings and systems for the request form")
    def options(request: Request):
        authz = _actor(request)
        with _transaction(db) as cur:
            return tickets.request_options(cur, authz)

    @router.get("/{ticket_id}", summary="One ticket with its messages, history and allowed actions")
    def get_ticket(request: Request, ticket_id: int = TICKET_ID):
        authz = _actor(request)
        with _transaction(db) as cur:
            return tickets.get_ticket(cur, ticket_id, authz)

    @router.post("", status_code=201, summary="Open a request ticket")
    def create(request: Request, body: RequestCreate):
        authz = _actor(request)
        with _transaction(db) as cur:
            return tickets.get_ticket(cur, tickets.create_request(cur, body.model_dump(), authz), authz)

    @router.post("/{ticket_id}/start", summary="Start work")
    def start(request: Request, ticket_id: int = TICKET_ID):
        return change(request, ticket_id, tickets.start)

    @router.post("/{ticket_id}/assign", summary="Change the owner and helpers")
    def assign(request: Request, body: Assignment, ticket_id: int = TICKET_ID):
        return change(request, ticket_id, tickets.assign, body.owner_user_id, body.helper_user_ids)

    @router.post("/{ticket_id}/resolve", summary="Report the work done; the ticket waits for confirmation")
    def resolve(request: Request, body: Resolution, ticket_id: int = TICKET_ID):
        return change(request, ticket_id, tickets.resolve, body.reason)

    @router.post("/{ticket_id}/confirm", summary="Confirm the fix (resolves the incident) or return it")
    def confirm(request: Request, body: Confirmation, ticket_id: int = TICKET_ID):
        return change(request, ticket_id, tickets.confirm, body.approved, body.note, resolve_incident=resolve_incident)

    @router.post("/{ticket_id}/due", summary="Change the due time")
    def due(request: Request, body: Due, ticket_id: int = TICKET_ID):
        return change(request, ticket_id, tickets.change_due, body.due_at)

    @router.post("/{ticket_id}/hand-over", summary="The owner gives the ticket to another team member")
    def hand_over(request: Request, body: HandOver, ticket_id: int = TICKET_ID):
        return change(request, ticket_id, tickets.hand_over, body.owner_user_id, body.reason)

    @router.post("/{ticket_id}/send-back", summary="Return a ticket that is not yours to the team leader")
    def send_back(request: Request, body: Reopening, ticket_id: int = TICKET_ID):
        return change(request, ticket_id, tickets.send_back, body.note)

    @router.post("/{ticket_id}/move", summary="Move the ticket to another team")
    def move(request: Request, body: Move, ticket_id: int = TICKET_ID):
        return change(request, ticket_id, tickets.move_team, body.team_id, body.reason)

    @router.post("/{ticket_id}/reopen", summary="Reopen a resolved ticket")
    def reopen(request: Request, body: Reopening, ticket_id: int = TICKET_ID):
        return change(request, ticket_id, tickets.reopen, body.note)

    @router.post("/{ticket_id}/solution", summary="Approve the solution of a resolved ticket, or remove the approval")
    def solution(request: Request, body: Approval, ticket_id: int = TICKET_ID):
        return change(request, ticket_id, tickets.approve_solution, body.approved, body.reason)

    @router.post("/{ticket_id}/messages", summary="Ask or answer a question")
    def message(request: Request, body: Message, ticket_id: int = TICKET_ID):
        return change(request, ticket_id, tickets.add_message, body.kind, body.text)

    return router
