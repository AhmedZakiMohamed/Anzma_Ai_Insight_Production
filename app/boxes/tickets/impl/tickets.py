"""Ticket rules (DESIGN.md sections 6-8). Who sees a ticket: its team, helpers, requester and the Administrator, inside their
building / system scope; anyone else gets "not found". The server decides every action; ``actions`` in the detail is that decision."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.boxes.config.api import building_time
from app.boxes.db import api as da
from app.boxes.identity import api as identity
from app.boxes.tickets.impl import mail
from app.boxes.tickets.impl.assignment import PRIORITY, on_schedule, pick_team
from app.boxes.tickets.impl.teams import _no_nul
from app.boxes.tickets.types import TeamError

SIMILAR = 3   # past solutions shown, on the ticket and in the chat
_NOT_FOUND = (404, "TICKET_NOT_FOUND", "The ticket does not exist.")


def _invalid(message: str) -> TeamError:
    return TeamError(422, "TICKET_INVALID", message)


def _forbidden() -> TeamError:
    return TeamError(403, "AUTH_FORBIDDEN", "This account cannot do this on this ticket.")


def _wrong_status(status: str) -> TeamError:
    return TeamError(409, "TICKET_WRONG_STATUS", f"Not possible while the ticket is {status}.")


def _text(value: str, name: str, limit: int = 2000) -> str:
    _no_nul(value)
    value = value.strip()
    if not 1 <= len(value) <= limit:
        raise _invalid(f"{name} has 1 to {limit} characters.")
    return value


def number(ticket_id: int) -> str:
    return f"T-{ticket_id:04d}"


def _iso(value: datetime | None) -> str | None:
    return value and value.astimezone(timezone.utc).isoformat()


def _person(row: dict) -> dict | None:
    if row["user_id"] is None:
        return None
    return {"user_id": row["user_id"], "name": row["display_name"], "email": row["email"]}


def _due(team: dict, priority: str, start: datetime) -> datetime:
    return start + timedelta(hours=team[f"{priority}_hours"])


def _people(cur, user_ids: list[int]) -> dict[int, dict]:
    return {p["user_id"]: p for p in da.team_people(cur, user_ids)} if user_ids else {}


def _building(cur, building_id: int) -> dict | None:
    return next(iter(da.building_schedule_rows(cur, [building_id])), None)


def scheduled_user(cur, team_id: int, schedule: list[dict], building: dict | None, now: datetime) -> int | None:
    """Who the team's schedule names at ``now`` in the building's time; only a current member counts."""
    local, working = building_time(now, building)
    user_id = on_schedule(schedule, local.isoweekday(), working)
    if user_id is None or user_id not in {m["user_id"] for m in da.team_member_rows(cur, [team_id])}:
        return None
    return user_id


def _default_owner(cur, team: dict, building_id: int, system: str | None, now: datetime) -> int | None:
    """The scheduled person, else the person on duty, else the team leader; disabled accounts are skipped, and so is a
    scheduled person who cannot open the ticket."""
    schedule = da.team_schedule_rows(cur, [team["team_id"]])
    scheduled = scheduled_user(cur, team["team_id"], schedule, _building(cur, building_id), now) if schedule else None
    if scheduled is not None and not mail._sees(cur, scheduled, {"building_id": building_id, "system_type_code": system}):
        scheduled = None
    wanted = [u for u in (scheduled, team["on_duty_user_id"], team["leader_user_id"]) if u is not None]
    people = _people(cur, wanted)
    return next((u for u in wanted if u in people and people[u]["active"]), None)


def _insert(cur, team: dict, values: dict, actor: int | None, now: datetime) -> int | None:
    owner = _default_owner(cur, team, values["building_id"], values["system_type_code"], now)
    ticket_id = da.insert_ticket(cur, {**values, "team_id": team["team_id"], "owner_user_id": owner, "created_by": actor,
                                       "due_at": _due(team, values["priority"], now)})
    if ticket_id is not None:
        da.insert_ticket_history(cur, ticket_id, "created", values["kind"], actor)
        mail.queue(cur, ticket_id, "assigned", [owner], actor)
    return ticket_id


def open_incident_tickets(cur) -> int:
    """One ticket for each new incident, and a higher priority where an incident got worse. Safe to repeat; returns the
    number of tickets opened. No matching and no default team: that incident simply gets none."""
    teams = {t["team_id"]: t for t in da.team_rows(cur)}
    default = next((i for i, t in teams.items() if t["is_default"]), None)
    rules = da.team_rule_rows(cur, list(teams)) if teams else []
    opened = 0
    for row in da.incidents_without_ticket(cur) if teams else []:
        now = datetime.now(timezone.utc)
        working = building_time(now, _building(cur, row["building_id"]))[1]
        team_id = pick_team(rules, row["building_id"], row["system_type_code"], row["severity"], working) or default
        if team_id is None:
            continue
        values = {k: row[k] for k in ("incident_id", "title", "building_id", "system_type_code", "equipment")}
        values.update(kind="incident", priority=PRIORITY[row["severity"]])
        opened += _insert(cur, teams[team_id], values, None, now) is not None
    for row in da.outgrown_ticket_rows(cur):
        priority = PRIORITY[row["severity"]]
        due = min(row["due_at"], _due(teams[row["team_id"]], priority, row["created_at"]))
        da.update_ticket(cur, row["ticket_id"], {"priority": priority, "due_at": due})
        da.insert_ticket_history(cur, row["ticket_id"], "priority_raised", priority, None)
    return opened


def open_incident_ticket(cur, incident_id: int) -> int | None:
    """The id of the incident's unresolved ticket, if any."""
    return da.open_ticket_id(cur, incident_id)


def create_request(cur, data: dict, authz) -> int:
    if not authz.allows("tickets.create"):
        raise _forbidden()
    title = _text(data["title"], "The title", 200)
    equipment, notes = (data.get("equipment") or "").strip(), data.get("notes") or ""
    _no_nul(equipment, notes, data.get("system_type_code"))
    if len(equipment) > 200 or len(notes) > 2000:
        raise _invalid("Equipment takes 200 characters and notes 2000.")
    if data["priority"] not in PRIORITY.values():
        raise _invalid("The priority is urgent, normal or low.")
    system = data.get("system_type_code")
    # Scope first, so a restricted account cannot probe which buildings exist.
    if not authz.allows_scope(data["building_id"], system):
        raise TeamError(403, "TICKET_SCOPE_FORBIDDEN", "That building or system is outside your scope.")
    if system is not None and system not in da.known_system_codes(cur, [system]):
        raise _invalid("The selected system type does not exist.")
    team = next(iter(da.team_rows(cur, data["team_id"])), None)
    if team is None:
        raise _invalid("The selected team does not exist.")
    if data["building_id"] not in {b["building_id"] for b in identity.scope_choices(cur, authz)["buildings"]}:
        raise _invalid("The selected building does not exist.")
    now = datetime.now(timezone.utc)
    owner = _default_owner(cur, team, data["building_id"], system, now)
    if owner is not None:   # an owner who cannot open the ticket would never hear of it
        access = identity.rbac.load_authorization(cur, owner).for_permissions(["tickets.view"])
        if not access.allows_scope(data["building_id"], system):
            raise _invalid("This team cannot open a ticket for that building and system. "
                           "Choose a system or another team.")
    values = {"title": title, "kind": "request", "priority": data["priority"], "building_id": data["building_id"],
              "system_type_code": system, "equipment": equipment or None, "notes": notes}
    return _insert(cur, team, values, authz.user_id, now)


def _visible(row: dict, authz) -> bool:
    involved = (row["is_member"] or row["is_helper"] or "Administrator" in authz.role_names
                or authz.user_id in (row["leader_user_id"], row["manager_user_id"], row["owner_user_id"], row["created_by"]))
    return involved and authz.allows_scope(row["building_id"], row["system_type_code"])


def _load(cur, ticket_id: int, authz, *, lock: bool = False) -> dict:
    if lock:
        da.lock_ticket(cur, ticket_id)
    row = next(iter(da.ticket_rows(cur, authz.user_id, ticket_id=ticket_id)), None)
    if row is None or not _visible(row, authz):
        raise TeamError(*_NOT_FOUND)
    return row


def _actions(row: dict, authz) -> dict:
    working = row["is_helper"] or authz.user_id == row["owner_user_id"]
    leader = authz.user_id == row["leader_user_id"]
    is_open = row["status"] != "resolved"
    can_resolve = working and is_open
    if can_resolve and row["incident_id"] is not None:   # resolving also resolves the incident: same permission and scope
        incidents = authz.for_permissions(["incidents.resolve"])
        can_resolve = (incidents.allows("incidents.resolve")
                       and incidents.allows_scope(row["building_id"], row["system_type_code"]))
    return {"can_start": working and row["status"] == "new",
            "can_assign": is_open and (leader or authz.user_id == row["manager_user_id"]
                                       or "Administrator" in authz.role_names),
            "can_resolve": can_resolve,
            "can_reopen": leader and not is_open,
            "can_ask": working and is_open,
            "can_answer": leader and is_open,
            "can_approve": not is_open and bool(row["reason"]) and (leader or "Administrator" in authz.role_names)}


def _allow(row: dict, authz, action: str, *, status_ok: bool) -> None:
    if not status_ok:
        raise _wrong_status(row["status"])
    if not _actions(row, authz)[action]:
        raise _forbidden()


def _summary(row: dict) -> dict:
    owner = {"user_id": row["owner_user_id"], "display_name": row["owner_name"], "email": row["owner_email"]}
    return {"id": row["ticket_id"], "number": number(row["ticket_id"]),
            **{k: row[k] for k in ("title", "kind", "status", "priority", "incident_id", "building_id", "building_code",
                                   "system_type_code", "equipment", "team_id", "team_name")},
            "owner": _person(owner), "created_at": _iso(row["created_at"]), "due_at": _iso(row["due_at"]),
            "resolved_at": _iso(row["resolved_at"]), "email_not_sent": bool(row["email_not_sent"]),
            "escalated": row["escalated_at"] is not None}


def list_tickets(cur, authz, *, mine: bool = False, status: str | None = None, incident_id: int | None = None,
                 limit: int = 100, offset: int = 0) -> dict:
    # shortcut: scope is filtered here, not in SQL; move it into the query past a few thousand tickets
    rows = [r for r in da.ticket_rows(cur, authz.user_id, incident_id=incident_id)
            if _visible(r, authz) and status in (None, r["status"])
            and (not mine or r["is_helper"] or r["owner_user_id"] == authz.user_id)]
    return {"items": [_summary(r) for r in rows[offset:offset + limit]], "total": len(rows)}


def _assignable(cur, row: dict) -> list[dict]:
    """Active members of the team, and its leader."""
    ids = [m["user_id"] for m in da.team_member_rows(cur, [row["team_id"]])]
    if row["leader_user_id"] is not None and row["leader_user_id"] not in ids:
        ids.append(row["leader_user_id"])
    people = _people(cur, ids)
    return [_person(people[u]) for u in ids if u in people and people[u]["active"]]


def similar_tickets(cur, row: dict, authz) -> list[dict]:
    """The resolved tickets with a reason, of the same equipment (building, system and name), that the caller may see:
    approved solutions first, then the newest."""
    if not row["equipment"]:
        return []
    found = [r for r in da.ticket_rows(cur, authz.user_id)
             if r["ticket_id"] != row["ticket_id"] and r["status"] == "resolved" and r["reason"]
             and all(r[k] == row[k] for k in ("building_id", "system_type_code"))
             and (r["equipment"] or "").casefold() == row["equipment"].casefold() and _visible(r, authz)]
    return sorted(found, key=lambda r: (r["solution_approved_at"] is not None, r["resolved_at"]), reverse=True)


def _past_solutions(cur, row: dict, authz) -> list[dict]:
    """Approved solutions of similar tickets, for a ticket still being worked on."""
    if row["status"] == "resolved":
        return []
    approved = [r for r in similar_tickets(cur, row, authz) if r["solution_approved_at"] is not None]
    return [{"id": r["ticket_id"], "number": number(r["ticket_id"]), "reason": r["reason"]} for r in approved[:SIMILAR]]


def get_ticket(cur, ticket_id: int, authz) -> dict:
    row = _load(cur, ticket_id, authz)
    actions = _actions(row, authz)
    resolver = _people(cur, [row["resolved_by"]] if row["resolved_by"] is not None else [])
    return {**_summary(row), "helpers": [_person(p) for p in da.ticket_helper_rows(cur, ticket_id)],
            "notes": row["notes"], "reason": row["reason"],
            "solution_approved": row["solution_approved_at"] is not None, "past_solutions": _past_solutions(cur, row, authz),
            "resolved_by": next(map(_person, resolver.values()), None),
            "messages": [{"id": m["id"], "kind": m["kind"], "text": m["text"], "author": _person(m),
                          "created_at": _iso(m["created_at"])} for m in da.ticket_message_rows(cur, ticket_id)],
            "history": [{"id": h["id"], "action": h["action"], "detail": h["detail"], "actor": _person(h),
                         "created_at": _iso(h["created_at"])} for h in da.ticket_history_rows(cur, ticket_id)],
            "assignable": _assignable(cur, row) if actions["can_assign"] else [], "actions": actions}


def start(cur, ticket_id: int, authz) -> None:
    row = _load(cur, ticket_id, authz, lock=True)
    _allow(row, authz, "can_start", status_ok=row["status"] == "new")
    da.update_ticket(cur, ticket_id, {"status": "in_progress"})
    da.insert_ticket_history(cur, ticket_id, "started", "", authz.user_id)


def assign(cur, ticket_id: int, owner: int, helpers: list[int], authz) -> None:
    row = _load(cur, ticket_id, authz, lock=True)
    _allow(row, authz, "can_assign", status_ok=row["status"] != "resolved")
    helpers = [u for u in dict.fromkeys(helpers) if u != owner]
    allowed = {p["user_id"] for p in _assignable(cur, row)}
    if not {owner, *helpers} <= allowed:
        raise _invalid("The owner and helpers are active members of the ticket's team.")
    # a new owner: tell the owner and every helper; the same owner: only the people added
    before = {p["user_id"] for p in da.ticket_helper_rows(cur, ticket_id)}
    told = [owner, *helpers] if owner != row["owner_user_id"] else [u for u in helpers if u not in before]
    mail.queue(cur, ticket_id, "assigned", told, authz.user_id)
    da.update_ticket(cur, ticket_id, {"owner_user_id": owner})
    da.set_ticket_helpers(cur, ticket_id, helpers)
    names = _people(cur, [owner, *helpers])
    detail = "owner: " + names[owner]["display_name"]
    if helpers:
        detail += "; helpers: " + ", ".join(names[u]["display_name"] for u in helpers)
    da.insert_ticket_history(cur, ticket_id, "assigned", detail, authz.user_id)


def resolve(cur, ticket_id: int, reason: str, authz, *, resolve_incident) -> None:
    """``resolve_incident(incident_id)`` commits by itself, so it runs first: if saving the ticket then fails, the user
    resolves again and the already-resolved incident is accepted."""
    row = _load(cur, ticket_id, authz, lock=True)
    reason = _text(reason, "The reason")
    _allow(row, authz, "can_resolve", status_ok=row["status"] != "resolved")
    if row["incident_id"] is not None:
        try:
            resolve_incident(row["incident_id"])
        except ValueError:   # the only illegal move to "resolved" is from "resolved"
            pass
    da.update_ticket(cur, ticket_id, {"status": "resolved", "reason": reason, "resolved_by": authz.user_id,
                                      "resolved_at": datetime.now(timezone.utc)})
    da.insert_ticket_history(cur, ticket_id, "resolved", reason, authz.user_id)
    mail.queue(cur, ticket_id, "resolved", [row["leader_user_id"], row["manager_user_id"]], authz.user_id, reason)


def reopen(cur, ticket_id: int, note: str, authz) -> None:
    """The ticket only: a resolved incident is final. The old reason stays in the history."""
    row = _load(cur, ticket_id, authz, lock=True)
    note = _text(note, "The note")
    _allow(row, authz, "can_reopen", status_ok=row["status"] == "resolved")
    da.update_ticket(cur, ticket_id, {"status": "in_progress", "reason": None, "resolved_by": None, "resolved_at": None,
                                      "solution_approved_by": None, "solution_approved_at": None})
    da.insert_ticket_history(cur, ticket_id, "reopened", note, authz.user_id)
    helpers = [p["user_id"] for p in da.ticket_helper_rows(cur, ticket_id)]
    mail.queue(cur, ticket_id, "reopened", [row["owner_user_id"], *helpers], authz.user_id, note)


def approve_solution(cur, ticket_id: int, approved: bool, reason: str, authz) -> None:
    """Mark a resolved ticket's reason as an approved solution, or remove the mark. Repeating either changes nothing.
    ``reason`` is the text the approver read: approving text that has changed since is refused."""
    row = _load(cur, ticket_id, authz, lock=True)
    _allow(row, authz, "can_approve", status_ok=row["status"] == "resolved")
    if approved and reason != row["reason"]:
        raise TeamError(409, "TICKET_CHANGED", "The solution text changed. Read it again before approving.")
    if approved == (row["solution_approved_at"] is not None):
        return
    da.update_ticket(cur, ticket_id, {"solution_approved_by": authz.user_id if approved else None,
                                      "solution_approved_at": datetime.now(timezone.utc) if approved else None})
    da.insert_ticket_history(cur, ticket_id, "solution_approved" if approved else "solution_removed", "", authz.user_id)


def add_message(cur, ticket_id: int, kind: str, text: str, authz) -> None:
    """``kind``: question (owner and helpers) or answer (team leader)."""
    row = _load(cur, ticket_id, authz, lock=True)
    text = _text(text, "The text")
    _allow(row, authz, "can_ask" if kind == "question" else "can_answer", status_ok=row["status"] != "resolved")
    if kind == "question":
        told = [row["leader_user_id"]]
    else:   # whoever asked last
        told = [m["user_id"] for m in da.ticket_message_rows(cur, ticket_id) if m["kind"] == "question"][-1:]
    da.insert_ticket_message(cur, ticket_id, kind, text, authz.user_id)
    mail.queue(cur, ticket_id, kind, told, authz.user_id, text)


def request_options(cur, authz) -> dict:
    """The request form's choices: every team's id and name, buildings and systems inside the caller's scope. ``any_system``:
    whether a request for that building may name no system."""
    if not authz.allows("tickets.create"):
        raise _forbidden()
    choices = identity.scope_choices(cur, authz)
    return {"teams": [{"id": t["team_id"], "name": t["name"]} for t in da.team_rows(cur)], **choices,
            "buildings": [{**b, "any_system": authz.allows_scope(b["building_id"], None)} for b in choices["buildings"]]}
