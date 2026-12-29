"""What the chat may read of tickets (DESIGN.md section 10). Read-only: every call is its own READ ONLY transaction, so the
database itself refuses a write from here. ``authz`` is the signed-in user's Authorization, already limited to the permission
the read needs; a ticket or team outside it is absent, never "refused". People leave as a name only, without email."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone

from app.boxes.db import api as da
from app.boxes.tickets.impl.tickets import _load, _people, _summary, _visible, request_options, scheduled_user
from app.boxes.tickets.types import TeamError

SIMILAR = 3


def _meet(*values) -> bool:
    """Whether scope values can all hold at once; None = any."""
    return len({v for v in values if v is not None}) <= 1


def _shown(row: dict) -> dict:
    return {**_summary(row), "owner": row["owner_name"]}


def _on_duty(cur, authz, team: dict, schedule: list[dict], rules: list[dict], buildings: list[dict],
             building_id: int | None) -> str | None:
    """Who is on duty now. A schedule goes by building time, so where the answers differ each building is named."""
    ruled = {r["building_id"] for r in rules if r["team_id"] == team["team_id"]}
    places = [b for b in buildings if schedule and authz.allows_building(b["building_id"])
              and (b["building_id"] == building_id if building_id is not None
                   else not ruled or None in ruled or b["building_id"] in ruled)]
    now, found = datetime.now(timezone.utc), {}
    for place in places or [None]:
        scheduled = scheduled_user(cur, team["team_id"], schedule, place, now) if place else None
        wanted = [u for u in (scheduled, team["on_duty_user_id"]) if u is not None]
        people = _people(cur, wanted)
        name = next((people[u]["display_name"] for u in wanted if u in people and people[u]["active"]), None)
        if name is not None:
            found.setdefault(name, []).append(place and place["building_code"])
    if len(found) < 2:
        return next(iter(found), None)
    return ", ".join(f"{name} ({', '.join(codes)})" for name, codes in found.items())


def _handlers(cur, authz, building_id: int | None, system: str | None) -> list[dict]:
    """The teams whose rules cover something in the caller's scope (and the asked building / system), or else the default team,
    which gets what no rule matches. A team without rules is shown to an unrestricted account only, as on the Teams screen."""
    if not any(_meet(s.building_id, building_id) and _meet(s.system_type_code, system) for s in authz.scopes):
        return []
    teams = da.team_rows(cur)
    rules = da.team_rule_rows(cur, [t["team_id"] for t in teams]) if teams else []
    ruled = {r["team_id"] for r in rules}
    handling = {r["team_id"] for r in rules for s in authz.scopes
                if _meet(s.building_id, r["building_id"], building_id) and _meet(s.system_type_code, r["system_type_code"], system)}
    if authz.is_unrestricted and building_id is None and system is None:
        handling |= {t["team_id"] for t in teams} - ruled
    chosen = [t for t in teams if t["team_id"] in handling] or [t for t in teams if t["is_default"]]   # default only when no rule team
    schedule = da.team_schedule_rows(cur, [t["team_id"] for t in chosen]) if chosen else []
    buildings = da.building_schedule_rows(cur) if schedule else []
    out = []
    for team in chosen:
        days = [s for s in schedule if s["team_id"] == team["team_id"]]
        out.append({"team_id": team["team_id"], "name": team["name"], "helps_with": team["helps_with"],
                    "on_duty": _on_duty(cur, authz, team, days, rules, buildings, building_id),
                    "by_rule": team["team_id"] in handling})
    return out


class TicketReads:
    def __init__(self, db):
        self._db = db

    @contextmanager
    def _cursor(self):
        conn = self._db.connection()
        try:
            with conn.cursor() as cur:
                da.begin_read_only(cur)
                yield cur
        finally:
            conn.close()

    def who_handles(self, authz, *, building_code: str | None = None, system: str | None = None) -> list[dict]:
        """[{team_id, name, helps_with, on_duty, by_rule}]; empty for a building or system outside the caller's scope and for an
        unknown building alike."""
        with self._cursor() as cur:
            building_id = None
            if building_code is not None:
                building_id = da.building_ids_by_code(cur, [building_code]).get(building_code)
                if building_id is None:
                    return []
            return _handlers(cur, authz, building_id, system)

    def ticket(self, ticket_id: int, authz) -> dict | None:
        with self._cursor() as cur:
            try:
                return _shown(_load(cur, ticket_id, authz))
            except TeamError:
                return None

    def my_open(self, authz) -> list[dict]:
        """The caller's unresolved tickets (owner or helper), the soonest due first."""
        with self._cursor() as cur:
            rows = [r for r in da.ticket_rows(cur, authz.user_id) if r["status"] != "resolved" and _visible(r, authz)
                    and (r["is_helper"] or r["owner_user_id"] == authz.user_id)]
        return [_shown(r) for r in sorted(rows, key=lambda r: r["due_at"])]

    def ticket_of_alert(self, alert_id: int, authz) -> int | None:
        with self._cursor() as cur:
            alerts = da.incident_alert_scopes(cur, alert_id=alert_id)
            rows = da.ticket_rows(cur, authz.user_id, incident_id=alerts[0]["incident_id"]) if alerts else []
        return next((r["ticket_id"] for r in rows if _visible(r, authz)), None)

    def advice(self, ticket_id: int, authz, incidents) -> dict | None:
        """{ticket, incident_id, similar}. ``incidents``: the Authorization for incidents.view, or None. ``incident_id`` is given
        only when that would open the incident's own page. ``similar``: the newest resolved tickets of the same equipment
        (building, system and name) that the caller may see."""
        with self._cursor() as cur:
            try:
                row = _load(cur, ticket_id, authz)
            except TeamError:
                return None
            incident_id = row["incident_id"]
            if incident_id is not None:
                alerts = da.incident_alert_scopes(cur, incident_id=incident_id)
                if incidents is None or not alerts or not incidents.allows_building(row["building_id"]) or not all(
                        incidents.allows_scope(a["building_id"], a["system_type_code"]) for a in alerts):
                    incident_id = None

            def same(other: dict) -> bool:
                return (all(other[k] == row[k] for k in ("building_id", "system_type_code"))
                        and (other["equipment"] or "").casefold() == row["equipment"].casefold())

            similar = [r for r in da.ticket_rows(cur, authz.user_id) if row["equipment"] and r["ticket_id"] != ticket_id
                       and r["status"] == "resolved" and r["reason"] and same(r) and _visible(r, authz)]
        similar = sorted(similar, key=lambda r: r["resolved_at"], reverse=True)[:SIMILAR]
        return {"ticket": _shown(row), "incident_id": incident_id,
                "similar": [{**_shown(r), "reason": r["reason"]} for r in similar]}

    def request_choices(self, authz, *, building_code: str | None = None, system: str | None = None) -> dict:
        """The form values a request can start with: only what the request form itself would offer this caller."""
        with self._cursor() as cur:
            options = request_options(cur, authz)
            buildings = options["buildings"]
            if building_code is not None:
                buildings = [b for b in buildings if b["building_code"] == building_code]
            building_id = buildings[0]["building_id"] if len(buildings) == 1 else None
            system = system if system in {s["code"] for s in options["system_types"]} else None
            if building_id is not None and system is not None and not authz.allows_scope(building_id, system):
                system = None
            teams = _handlers(cur, authz, building_id, system) if building_id is not None or system is not None else []
        teams = [t for t in teams if t["by_rule"]] or teams
        return {"building_id": building_id, "system_type_code": system, "team_id": teams[0]["team_id"] if len(teams) == 1 else None}


def ticket_reads(db) -> TicketReads:
    """``db``: the DB box's ConnectionProvider."""
    return TicketReads(db)
