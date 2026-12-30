"""Tickets stage 4 (docs/plans/specs/tickets/PLAN_STAGE4.md): approved solutions. No database: the in-memory store of the lifecycle tests."""
from __future__ import annotations

from app.boxes.identity.api import Scope
from app.boxes.tickets import api as tickets
from tests.unit.test_ticket_lifecycle import DUTY, LEAD, OUTSIDER, incident_ticket, refused, store, who  # noqa: F401  (fixture)


def solve(ticket, reason="replaced the belt"):
    tickets.resolve(None, ticket, reason, who(DUTY))
    tickets.confirm(None, ticket, True, "", who(LEAD), resolve_incident=lambda i: None)


def request(equipment="ch-1", **values):
    data = {"title": "Hot again", "building_id": 1, "system_type_code": "HVAC", "equipment": equipment, "priority": "normal",
            "team_id": 7, "notes": "", **values}
    return tickets.create_request(None, data, who(OUTSIDER))


def detail(ticket, user=DUTY, **kwargs):
    return tickets.get_ticket(None, ticket, who(user, **kwargs))


def test_only_the_team_leader_or_an_administrator_approves_or_removes(store):
    ticket = incident_ticket(store)
    solve(ticket)
    for authz in (who(DUTY), who(OUTSIDER, role="Administrator", scopes=[Scope(2, None)])):
        refused(403 if authz.user_id == DUTY else 404, lambda: tickets.approve_solution(None, ticket, True, "replaced the belt", authz))
    assert not detail(ticket)["actions"]["can_approve"] and not detail(ticket)["solution_approved"]
    tickets.approve_solution(None, ticket, True, "replaced the belt", who(LEAD))
    tickets.approve_solution(None, ticket, True, "replaced the belt", who(LEAD))                       # repeating writes no second entry
    refused(403, lambda: tickets.approve_solution(None, ticket, False, "replaced the belt", who(DUTY)))
    assert detail(ticket)["solution_approved"]
    tickets.approve_solution(None, ticket, False, "replaced the belt", who(OUTSIDER, role="Administrator"))
    assert not detail(ticket)["solution_approved"]
    assert [h["action"] for h in detail(ticket)["history"]][-2:] == ["solution_approved", "solution_removed"]


def test_only_a_resolved_ticket_with_a_reason_is_approved(store):
    ticket = incident_ticket(store)
    refused(409, lambda: tickets.approve_solution(None, ticket, True, "replaced the belt", who(LEAD)))
    solve(ticket)
    store.tickets[ticket]["reason"] = None
    refused(403, lambda: tickets.approve_solution(None, ticket, True, "replaced the belt", who(LEAD)))


def test_a_reopened_and_resolved_again_ticket_is_not_approved(store):
    ticket = incident_ticket(store)
    solve(ticket)
    tickets.approve_solution(None, ticket, True, "replaced the belt", who(LEAD))
    tickets.reopen(None, ticket, "noise is back", who(LEAD))
    assert not detail(ticket)["solution_approved"]
    solve(ticket, "something else")
    assert not detail(ticket)["solution_approved"]


def test_approving_text_that_changed_since_it_was_read_is_refused(store):
    ticket = incident_ticket(store)
    solve(ticket)
    tickets.reopen(None, ticket, "noise is back", who(LEAD))
    solve(ticket, "something else")
    refused(409, lambda: tickets.approve_solution(None, ticket, True, "replaced the belt", who(LEAD)))
    assert not detail(ticket)["solution_approved"]


def test_a_new_ticket_on_the_same_equipment_shows_only_the_approved_solution(store):
    old = incident_ticket(store)
    solve(old)
    new = request()
    assert detail(new)["past_solutions"] == []                                    # not approved yet
    tickets.approve_solution(None, old, True, "replaced the belt", who(LEAD))
    assert detail(new)["past_solutions"] == [{"id": old, "number": "T-0001", "reason": "replaced the belt"}]
    assert detail(request("CH-2"))["past_solutions"] == []
    assert detail(old)["past_solutions"] == []


def test_a_solution_of_a_ticket_the_user_cannot_see_is_never_shown(store):
    old = incident_ticket(store)
    solve(old)
    tickets.approve_solution(None, old, True, "replaced the belt", who(LEAD))
    new = request()
    assert detail(new, OUTSIDER)["past_solutions"] == []      # the requester sees the new ticket, not the team's old one
    assert detail(new)["past_solutions"]                      # a team member sees both
    refused(404, lambda: detail(new, scopes=[Scope(2, None)]))  # similar means the same building and system, so no other way in
