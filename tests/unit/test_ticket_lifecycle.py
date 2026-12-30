"""Tickets (docs/plans/specs/tickets, task 2). No database: the DB box's ticket functions are replaced by an in-memory store."""
from __future__ import annotations

from contextlib import nullcontext
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app.api import alerts_api, tickets_api
from app.boxes.alerts.impl.incident_engine import TRANSITIONS
from app.boxes.db import api as da
from app.boxes.identity import api as identity
from app.boxes.identity.api import Authorization, Scope
from app.boxes.tickets import api as tickets
from app.boxes.tickets.impl.tickets import confirm_recovered

BOSS, LEAD, DUTY, HELPER, OUTSIDER = 1, 2, 3, 4, 5
NOW = datetime(2026, 12, 28, 10, 0, tzinfo=timezone.utc)
PERMS = {"tickets.view", "tickets.create", "incidents.resolve", "tickets.work", "tickets.manage"}


class Store:
    def __init__(self):
        self.active = {BOSS, LEAD, DUTY, HELPER, OUTSIDER}
        self.teams = {7: {"team_id": 7, "name": "Mechanical", "is_default": True, "leader_user_id": LEAD,
                          "manager_user_id": None, "on_duty_user_id": DUTY, "urgent_hours": 4, "normal_hours": 24,
                          "low_hours": 72, "escalate_after_hours": 0}}
        self.members = {7: [DUTY, HELPER]}
        self.tickets, self.helpers, self.messages, self.history = {}, {}, [], []
        self.incidents = [{"incident_id": 50, "title": "Chiller hot", "severity": "critical", "building_id": 1,
                           "system_type_code": "HVAC", "equipment": "CH-1"}]
        self.fail_save = False
        self.emails = []
        self.rules, self.schedule = [], []
        self.buildings = {1: {}, 2: {}}   # working hours; empty = the defaults

    def person(self, user_id):
        return {"user_id": user_id, "display_name": f"u{user_id}", "email": f"u{user_id}@x.test",
                "active": user_id in self.active}

    def rows(self, cur, user_id, ticket_id=None, incident_id=None):
        out = []
        for i, t in sorted(self.tickets.items(), reverse=True):
            if ticket_id not in (None, i) or (incident_id is not None and t["incident_id"] != incident_id):
                continue
            team = self.teams[t["team_id"]]
            owner = next((u for u in (t["owner_user_id"], team["leader_user_id"]) if u in self.active), None)
            out.append({**t, "ticket_id": i, "team_name": team["name"], "building_code": f"B{t['building_id']}",
                        "leader_user_id": team["leader_user_id"], "manager_user_id": team["manager_user_id"],
                        "escalate_after_hours": team["escalate_after_hours"],
                        "owner_user_id": owner, "owner_name": f"u{owner}", "owner_email": f"u{owner}@x.test",
                        "is_member": user_id in self.members[t["team_id"]], "is_helper": user_id in self.helpers.get(i, []),
                        "handed_on": any(h["ticket_id"] == i and h["user_id"] == user_id
                                         and h["action"] in ("handed_over", "sent_back", "moved_team") for h in self.history),
                        "building_timezone": "Africa/Cairo", "incident_at": NOW if t["incident_id"] else None,
                        "email_not_sent": any(e["ticket_id"] == i and e["status"] in ("unsent", "failed")
                                              for e in self.emails)})
        return out

    def insert(self, cur, values):
        if values.get("incident_id") is not None and any(t["incident_id"] == values["incident_id"] for t in self.tickets.values()):
            return None
        ticket_id = len(self.tickets) + 1
        self.tickets[ticket_id] = {"status": "new", "reason": None, "resolved_by": None, "resolved_at": None,
                                   "created_at": NOW, "incident_id": None, "notes": "", "equipment": None,
                                   "escalated_at": None, "solution_approved_at": None, "validation": None, "validated_by": None, **values}
        return ticket_id

    def queue(self, cur, ticket_id, kind, recipient, event, note, actor, now):
        key = (ticket_id, kind, recipient, event)
        if all(e["key"] != key for e in self.emails):
            self.emails.append({"key": key, "email_id": len(self.emails) + 1, "ticket_id": ticket_id, "kind": kind,
                                "recipient_user_id": recipient, "event": event, "note": note, "actor_user_id": actor,
                                "created_at": now, "status": "pending", "attempts": 0})

    def pending(self, cur):
        return [dict(e) for e in self.emails if e["status"] in ("pending", "unsent")]

    def claim(self, cur, email_id, attempts):
        return next((e for e in self.pending(cur) if (e["email_id"], e["attempts"]) == (email_id, attempts)), None)

    def finish(self, cur, email_id, status, attempts, sent_at=None):
        self.emails[email_id - 1].update(status=status, attempts=attempts, sent_at=sent_at)

    def block(self, cur):
        for e in self.emails:
            if e["status"] == "pending":
                e["status"] = "unsent"

    def escalate(self, cur, ticket_id, now):
        ticket = self.tickets[ticket_id]
        if ticket["escalated_at"] or ticket["status"] == "resolved":
            return False
        ticket["escalated_at"] = now
        return True

    def update(self, cur, ticket_id, values):
        if self.fail_save:
            raise da.DbUnavailable("down")
        self.tickets[ticket_id].update(values)


@pytest.fixture
def store(monkeypatch):
    s = Store()
    fakes = {
        "lock_teams": lambda cur: None,
        "team_rows": lambda cur, team_id=None: [t for i, t in s.teams.items() if team_id in (None, i)],
        "team_rule_rows": lambda cur, ids: s.rules,
        "team_schedule_rows": lambda cur, ids: [r for r in s.schedule if r["team_id"] in ids],
        "building_schedule_rows": lambda cur, ids=None: [{"building_id": i, "building_code": f"B{i}", **row}
                                                         for i, row in s.buildings.items() if ids is None or i in ids],
        "mark_ticket_escalated": s.escalate,
        "team_member_rows": lambda cur, ids: [{"team_id": i, "user_id": u} for i in ids for u in s.members[i]],
        "team_people": lambda cur, ids: [s.person(u) for u in ids],
        "building_ids_by_code": lambda cur, codes: {c: int(c[1:]) for c in codes if c in ("B1", "B2")},
        "known_system_codes": lambda cur, codes: {c for c in codes if c in ("HVAC", "CCTV")},
        "ticket_rows": s.rows, "insert_ticket": s.insert, "update_ticket": s.update,
        "lock_ticket": lambda cur, i: None,
        "ticket_helper_rows": lambda cur, i: [s.person(u) for u in s.helpers.get(i, [])],
        "set_ticket_helpers": lambda cur, i, ids: s.helpers.update({i: list(ids)}),
        "ticket_message_rows": lambda cur, i: [m for m in s.messages if m["ticket_id"] == i],
        "insert_ticket_message": lambda cur, i, kind, text, author: s.messages.append(
            {"ticket_id": i, "id": len(s.messages) + 1, "kind": kind, "text": text, "created_at": NOW,
             "user_id": author, "display_name": f"u{author}", "email": f"u{author}@x.test"}),
        "ticket_history_rows": lambda cur, i: [h for h in s.history if h["ticket_id"] == i],
        "insert_ticket_history": lambda cur, i, action, detail, actor: s.history.append(
            {"ticket_id": i, "id": len(s.history) + 1, "action": action, "detail": detail, "created_at": NOW,
             "user_id": actor, "display_name": actor and f"u{actor}", "email": actor and f"u{actor}@x.test"}),
        "incidents_without_ticket": lambda cur: [i for i in s.incidents
                                                 if all(t["incident_id"] != i["incident_id"] for t in s.tickets.values())],
        "outgrown_ticket_rows": lambda cur: [],
        "administrator_ids": lambda cur: [BOSS], "setup_counts": lambda cur: {"roles": 1, "people": 2},
        "equipment_systems": lambda cur: [{"building_id": 1, "building_code": "B1", "system_type_code": "CCTV"}],
        "insert_ticket_email": s.queue, "pending_ticket_emails": s.pending, "claim_ticket_email": s.claim,
        "finish_ticket_email": s.finish, "block_ticket_emails": s.block,
    }
    monkeypatch.setattr(identity, "scope_choices", lambda cur, authz: {"buildings": [{"building_id": 1}, {"building_id": 2}]})
    for name, fake in fakes.items():
        monkeypatch.setattr(da, name, fake, raising=False)
    s.recovery = []   # the incident's alerts with the latest camera / link event
    monkeypatch.setattr(da, "incident_recovery_rows", lambda cur, i: s.recovery)
    s.scopes = {}   # user_id -> scopes; everyone sees everything unless a test narrows it
    monkeypatch.setattr(identity.rbac, "load_authorization",
                        lambda cur, user_id: who(user_id, scopes=s.scopes.get(user_id, (Scope(None, None),))))
    return s


def who(user_id, *, scopes=(Scope(None, None),), permissions=PERMS, role="Operation"):
    return Authorization(user_id, "", frozenset(permissions), tuple(scopes), (role,))


def refused(status, call):
    with pytest.raises(tickets.TeamError) as caught:
        call()
    assert caught.value.status == status, caught.value.message


def incident_ticket(store):
    assert tickets.open_incident_tickets(None) == 1
    return 1


def test_incident_ticket_goes_to_the_on_duty_person_with_priority_and_due(store):
    detail = tickets.get_ticket(None, incident_ticket(store), who(DUTY))
    assert (detail["number"], detail["priority"], detail["owner"]["user_id"]) == ("T-0001", "urgent", DUTY)
    assert datetime.fromisoformat(detail["due_at"]) > datetime.now(timezone.utc) + timedelta(hours=3)
    assert detail["email_not_sent"] is False


@pytest.mark.parametrize("blind, owner", [([DUTY], LEAD), ([DUTY, LEAD], HELPER), ([DUTY, LEAD, HELPER], BOSS)])
def test_automatic_ticket_goes_to_someone_who_can_open_it(store, blind, owner):
    store.scopes = {u: (Scope(None, "CCTV"),) for u in blind}   # the incident is HVAC
    tickets.open_incident_tickets(None)
    assert store.tickets[1]["owner_user_id"] == owner
    assert [h["action"] for h in store.history] == ["created", "assigned"] and "HVAC" in store.history[1]["detail"]


def test_setup_lists_a_system_nobody_can_open(store):
    admin = who(BOSS, permissions={"teams.manage"})
    assert tickets.setup_status(None, admin)["steps"] == {"roles": True, "people": True, "teams": True, "coverage": True}
    store.scopes = {u: (Scope(None, "HVAC"),) for u in (DUTY, LEAD, HELPER)}
    status = tickets.setup_status(None, admin)
    assert status["gaps"] == [{"building_code": "B1", "system_type_code": "CCTV", "team_name": "Mechanical"}]
    assert status["steps"]["coverage"] is False
    limited = who(BOSS, scopes=(Scope(None, "CCTV"),), permissions={"teams.manage"})   # cannot see the default team
    assert tickets.setup_status(None, limited)["gaps"][0]["team_name"] is None


def test_second_run_creates_no_duplicate(store):
    incident_ticket(store)
    assert tickets.open_incident_tickets(None) == 0 and len(store.tickets) == 1


def test_no_team_or_no_default_team_opens_no_ticket(store):
    store.teams[7]["is_default"] = False
    assert tickets.open_incident_tickets(None) == 0
    store.teams.clear()
    assert tickets.open_incident_tickets(None) == 0


def test_disabled_owner_shows_the_leader_and_stays_visible(store):
    ticket = incident_ticket(store)
    store.active.discard(DUTY)
    detail = tickets.get_ticket(None, ticket, who(LEAD))
    assert detail["owner"]["user_id"] == LEAD and detail["actions"]["can_resolve"]


def test_outside_scope_or_outside_team_is_not_found(store):
    ticket = incident_ticket(store)
    for authz in (who(DUTY, scopes=[Scope(2, None)]), who(OUTSIDER)):
        refused(404, lambda: tickets.get_ticket(None, ticket, authz))
        refused(404, lambda: tickets.resolve(None, ticket, "x", authz))
        assert tickets.list_tickets(None, authz)["total"] == 0
    assert tickets.get_ticket(None, ticket, who(OUTSIDER, role="Administrator"))["actions"]["can_assign"]


def test_request_for_another_building_is_refused(store):
    data = {"title": "Upgrade", "building_id": "B2", "system_type_code": "HVAC", "equipment": None,
            "priority": "low", "team_id": 7, "notes": ""}
    data["building_id"] = 2
    refused(403, lambda: tickets.create_request(None, data, who(OUTSIDER, scopes=[Scope(1, None)])))


def test_unknown_building_is_refused(store):
    data = {"title": "Upgrade", "building_id": 9, "system_type_code": None, "equipment": None, "priority": "low",
            "team_id": 7, "notes": ""}
    refused(422, lambda: tickets.create_request(None, data, who(OUTSIDER)))


def test_request_the_owner_could_not_open_is_refused(store):
    store.scopes[DUTY] = (Scope(None, "HVAC"),)
    data = {"title": "Upgrade", "building_id": 1, "system_type_code": None, "equipment": None, "priority": "low",
            "team_id": 7, "notes": ""}
    refused(422, lambda: tickets.create_request(None, data, who(OUTSIDER)))
    assert not store.tickets and not store.emails
    assert tickets.create_request(None, {**data, "system_type_code": "HVAC"}, who(OUTSIDER))


def test_request_options_say_which_buildings_allow_no_system(store):
    options = tickets.request_options(None, who(OUTSIDER, scopes=[Scope(1, "HVAC"), Scope(2, None)]))
    assert [b["any_system"] for b in options["buildings"]] == [False, True]


def test_requester_sees_their_own_request(store):
    data = {"title": "Upgrade", "building_id": 1, "system_type_code": None, "equipment": None, "priority": "low",
            "team_id": 7, "notes": ""}
    ticket = tickets.create_request(None, data, who(OUTSIDER))
    detail = tickets.get_ticket(None, ticket, who(OUTSIDER))
    assert detail["kind"] == "request" and not detail["actions"]["can_resolve"]


def test_resolve_needs_reason(store):
    ticket = incident_ticket(store)
    refused(422, lambda: tickets.resolve(None, ticket, "   ", who(DUTY)))


def test_resolve_needs_incident_permission(store):
    ticket = incident_ticket(store)
    authz = who(DUTY, permissions={"tickets.view", "tickets.work"})
    refused(403, lambda: tickets.resolve(None, ticket, "x", authz))


def done(ticket, resolved, by=DUTY, checker=LEAD):
    tickets.resolve(None, ticket, "replaced belt", who(by))
    tickets.confirm(None, ticket, True, "", who(checker), resolve_incident=resolved.append)


def test_resolve_waits_and_confirming_resolves_the_incident(store):
    ticket, resolved = incident_ticket(store), []
    tickets.resolve(None, ticket, "replaced belt", who(DUTY))
    assert resolved == [] and store.tickets[ticket]["status"] == "waiting"
    refused(403, lambda: tickets.confirm(None, ticket, True, "", who(DUTY), resolve_incident=resolved.append))
    tickets.confirm(None, ticket, True, "", who(LEAD), resolve_incident=resolved.append)
    assert resolved == [50] and store.tickets[ticket]["validation"] == "person"
    refused(403, lambda: tickets.reopen(None, ticket, "again", who(DUTY)))
    tickets.reopen(None, ticket, "again", who(LEAD))
    assert resolved == [50] and store.tickets[ticket]["status"] == "in_progress" and store.tickets[ticket]["reason"] is None


@pytest.mark.parametrize("worker", ["owner", "helper"])
def test_nobody_who_did_the_work_confirms_it(store, worker):
    ticket = incident_ticket(store)
    if worker == "owner":
        store.tickets[ticket]["owner_user_id"] = LEAD
    else:
        store.helpers[ticket] = [LEAD]
    store.tickets[ticket].update(status="waiting", reason="done", resolved_by=DUTY)
    refused(403, lambda: tickets.confirm(None, ticket, True, "", who(LEAD), resolve_incident=lambda i: None))


def test_returned_work_needs_a_note_and_is_never_closed_by_the_system(store):
    ticket = incident_ticket(store)
    store.recovery = [{"rule_id": "CCTV_OFFLINE_LONG", "latest": "CAMERA_ONLINE"}]
    tickets.resolve(None, ticket, "done", who(DUTY))
    refused(422, lambda: tickets.confirm(None, ticket, False, " ", who(LEAD), resolve_incident=lambda i: None))
    tickets.confirm(None, ticket, False, "picture still bad", who(LEAD), resolve_incident=lambda i: None)
    assert store.tickets[ticket]["status"] == "in_progress"
    tickets.resolve(None, ticket, "done again", who(DUTY))
    assert not confirm_recovered(None, ticket, resolve_incident=lambda i: None)


@pytest.mark.parametrize("alerts,closes", [
    ([{"rule_id": "CCTV_OFFLINE_LONG", "latest": "CAMERA_ONLINE"}], True),
    ([{"rule_id": "CCTV_OFFLINE_LONG", "latest": "CAMERA_OFFLINE"}], False),
    ([{"rule_id": "CCTV_OFFLINE_LONG", "latest": None}], False),
    ([{"rule_id": "NET_LINK_DOWN", "latest": "LINK_UP"}], False),
    ([], False),
])
def test_the_system_closes_only_a_camera_that_recovered(store, alerts, closes):
    ticket, resolved = incident_ticket(store), []
    store.recovery = alerts
    tickets.resolve(None, ticket, "done", who(DUTY))
    assert confirm_recovered(None, ticket, resolve_incident=resolved.append) is closes
    assert resolved == ([50] if closes else [])


def test_failure_after_the_incident_is_resolved_can_be_retried(store):
    ticket, calls = incident_ticket(store), []

    def resolve_incident(incident_id):
        calls.append(incident_id)
        if len(calls) > 1:
            raise ValueError("cannot move incident 50 from resolved to resolved")

    tickets.resolve(None, ticket, "done", who(DUTY))
    store.fail_save = True
    with pytest.raises(da.DbUnavailable):
        tickets.confirm(None, ticket, True, "", who(LEAD), resolve_incident=resolve_incident)
    assert store.tickets[ticket]["status"] == "waiting"
    store.fail_save = False
    tickets.confirm(None, ticket, True, "", who(LEAD), resolve_incident=resolve_incident)
    assert store.tickets[ticket]["status"] == "resolved"


def test_member_without_manage_sees_only_their_own(store):
    ticket = incident_ticket(store)
    plain = {"tickets.view", "tickets.work"}
    refused(404, lambda: tickets.get_ticket(None, ticket, who(HELPER, permissions=plain)))
    assert tickets.list_tickets(None, who(HELPER, permissions=plain))["total"] == 0
    assert tickets.list_tickets(None, who(HELPER))["total"] == 1


def test_working_needs_tickets_work(store):
    ticket = incident_ticket(store)
    assert not tickets.get_ticket(None, ticket, who(DUTY, permissions={"tickets.view"}))["actions"]["can_start"]


def test_owner_hands_over_and_keeps_reading(store):
    ticket = incident_ticket(store)
    plain = {"tickets.view", "tickets.work"}
    refused(403, lambda: tickets.hand_over(None, ticket, HELPER, "busy", who(HELPER)))
    refused(422, lambda: tickets.hand_over(None, ticket, OUTSIDER, "busy", who(DUTY)))
    refused(422, lambda: tickets.hand_over(None, ticket, LEAD, "busy", who(DUTY)))   # leader, not a member
    assert [p["user_id"] for p in tickets.get_ticket(None, ticket, who(DUTY))["hand_over_to"]] == [HELPER]
    tickets.hand_over(None, ticket, HELPER, "needs a fitter", who(DUTY, permissions=plain))
    assert store.tickets[ticket]["owner_user_id"] == HELPER
    before = tickets.get_ticket(None, ticket, who(DUTY, permissions=plain))
    assert not any(before["actions"].values())
    assert {(e["kind"], e["recipient_user_id"]) for e in store.emails} >= {("assigned", HELPER), ("handed_over", LEAD)}


def test_send_back_gives_it_to_the_leader(store):
    ticket = incident_ticket(store)
    tickets.send_back(None, ticket, "wrong team", who(DUTY))
    assert store.tickets[ticket]["owner_user_id"] == LEAD


def test_assignee_and_due_are_for_those_who_direct_the_team(store):
    due = datetime.now(timezone.utc) + timedelta(days=2)
    data = {"title": "Upgrade", "building_id": 1, "system_type_code": "HVAC", "equipment": None, "priority": "low",
            "team_id": 7, "notes": "", "assignee_user_id": HELPER, "due_at": due}
    refused(403, lambda: tickets.create_request(None, data, who(OUTSIDER)))
    ticket = tickets.create_request(None, data, who(LEAD))
    assert (store.tickets[ticket]["owner_user_id"], store.tickets[ticket]["due_at"]) == (HELPER, due)
    refused(422, lambda: tickets.change_due(None, ticket, due - timedelta(days=30), who(LEAD)))
    refused(403, lambda: tickets.change_due(None, ticket, due, who(HELPER)))


def test_assign_start_and_messages(store):
    ticket = incident_ticket(store)
    refused(403, lambda: tickets.assign(None, ticket, HELPER, [], who(DUTY)))
    refused(422, lambda: tickets.assign(None, ticket, OUTSIDER, [], who(LEAD)))
    tickets.assign(None, ticket, DUTY, [HELPER], who(LEAD))
    tickets.start(None, ticket, who(HELPER))
    refused(409, lambda: tickets.start(None, ticket, who(HELPER)))
    refused(403, lambda: tickets.add_message(None, ticket, "answer", "no", who(HELPER)))
    refused(422, lambda: tickets.add_message(None, ticket, "question", " ", who(HELPER)))
    tickets.add_message(None, ticket, "question", "which belt?", who(HELPER))
    tickets.add_message(None, ticket, "answer", "B40", who(LEAD))
    detail = tickets.get_ticket(None, ticket, who(LEAD))
    assert [m["kind"] for m in detail["messages"]] == ["question", "answer"]
    assert [p["user_id"] for p in detail["assignable"]] == [DUTY, HELPER, LEAD]


# ---- the incident status route -------------------------------------------------------------------------------------------------
class Alerts:
    def __init__(self):
        self.calls = []

    def set_incident_status(self, incident_id, status):
        self.calls.append((incident_id, status))
        raise ValueError("cannot move")


def test_incident_with_open_ticket_can_still_be_acknowledged():
    class Seen(Exception):
        pass

    class Ack(Alerts):
        def set_incident_status(self, incident_id, status):
            self.calls.append((incident_id, status))
            raise LookupError("reached the alerts box")

    alerts, api = Ack(), FastAPI()
    api.include_router(alerts_api.create_router(alerts, open_ticket=lambda i: 12))
    TestClient(api).post("/incidents/50/status", json={"status": "acknowledged"})
    assert alerts.calls == [(50, "acknowledged")]


def test_acknowledged_incident_can_be_resolved_from_its_ticket(store):
    ticket, status = incident_ticket(store), ["acknowledged"]

    def resolve_incident(incident_id):
        assert "resolved" in TRANSITIONS[status[0]]
        status[0] = "resolved"

    tickets.resolve(None, ticket, "done", who(DUTY))
    tickets.confirm(None, ticket, True, "", who(LEAD), resolve_incident=resolve_incident)
    assert status == ["resolved"] and store.tickets[ticket]["status"] == "resolved"


def test_incident_with_open_ticket_refuses_direct_resolve():
    alerts, api = Alerts(), FastAPI()
    api.include_router(alerts_api.create_router(alerts, open_ticket=lambda i: 12 if i == 50 else None))
    client = TestClient(api)
    res = client.post("/incidents/50/status", json={"status": "resolved"})
    assert res.status_code == 409 and alerts.calls == []
    assert res.json()["detail"]["ticket_id"] == 12 and res.json()["detail"]["ticket_number"] == "T-0012"
    assert client.post("/incidents/51/status", json={"status": "resolved"}).json() == {"detail": "cannot move"}


# ---- routes ---------------------------------------------------------------------------------------------------------------------
class Conn:
    def cursor(self):
        return nullcontext()

    def commit(self):
        pass

    rollback = close = commit


class Db:
    def connection(self):
        return Conn()


def test_ticket_routes_refuse_without_a_user_and_answer_404(store):
    api = FastAPI()
    api.include_router(tickets_api.create_ticket_router(Db(), Alerts()))

    @api.middleware("http")
    async def sign_in(request: Request, call_next):
        if request.headers.get("x-user"):
            request.state.principal = type("P", (), {"kind": "user"})()
            request.state.authorization = who(int(request.headers["x-user"]))
        return await call_next(request)

    client = TestClient(api)
    incident_ticket(store)
    assert client.get("/tickets").status_code == 403
    assert client.get("/tickets/1", headers={"x-user": str(OUTSIDER)}).status_code == 404
    assert client.get("/tickets/999", headers={"x-user": str(DUTY)}).status_code == 404
    assert client.get("/tickets?mine=true", headers={"x-user": str(DUTY)}).json()["total"] == 1
    assert client.post("/tickets/1/resolve", json={"reason": ""}, headers={"x-user": str(DUTY)}).status_code == 422
