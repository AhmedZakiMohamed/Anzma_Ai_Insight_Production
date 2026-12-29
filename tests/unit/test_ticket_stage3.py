"""Tickets stage 3 (PLAN_STAGE3.md "Done when"): escalation, on-duty schedule, rules by time of day. Same in-memory store."""
from __future__ import annotations

from datetime import datetime, time, timedelta, timezone

import pytest

from app.boxes.config.api import building_time
from app.boxes.db import api as da
from app.boxes.identity.api import Scope
from app.boxes.tickets import api as tickets
from app.boxes.tickets.impl.assignment import on_schedule, pick_team
from test_ticket_lifecycle import BOSS, DUTY, HELPER, LEAD, store, who  # noqa: F401  (store is a fixture)
from test_ticket_mail import DUE, mail, open_ticket, tick  # noqa: F401  (mail is a fixture)
from test_ticket_teams import BOSS as ADMIN, actor, team
from test_ticket_teams import store as teams_store  # noqa: F401  (a fixture)

ALWAYS_OPEN = {"work_start_local": time.min, "work_end_local": time.max, "non_working_weekdays": []}
CLOSED = {"non_working_weekdays": [1, 2, 3, 4, 5, 6, 7]}


def week(working=None, outside=None, team_id=7):
    return [{"team_id": team_id, "weekday": d, "working_user_id": working, "outside_user_id": outside} for d in range(1, 8)]


def escalations(mail):
    return [to for to, subject in mail.to() if subject == "Escalated"]


# ---- escalation
def test_one_escalation_email_per_ticket_after_due_plus_delay(store, mail):
    store.teams[7].update(manager_user_id=BOSS, escalate_after_hours=2)
    open_ticket(store)
    tick(DUE + timedelta(hours=1))
    assert not escalations(mail)
    tick(DUE + timedelta(hours=2))
    tick(DUE + timedelta(hours=3))
    store.teams[7]["manager_user_id"] = HELPER   # a new manager does not get a second one
    tick(DUE + timedelta(hours=4))
    assert escalations(mail) == ["u1@x.test"]
    assert tickets.get_ticket(None, 1, who(LEAD))["escalated"] is True
    assert store.tickets[1]["owner_user_id"] == DUTY


def test_no_escalation_after_resolved(store, mail):
    store.teams[7]["manager_user_id"] = BOSS
    open_ticket(store)
    store.tickets[1]["status"] = "resolved"
    tick(DUE + timedelta(hours=1))
    assert not escalations(mail)


def test_no_escalation_to_a_manager_outside_the_scope(store, mail):
    store.teams[7]["manager_user_id"] = BOSS
    store.scopes[BOSS] = (Scope(2, None),)
    open_ticket(store)
    tick(DUE + timedelta(hours=1))
    assert not escalations(mail) and tickets.get_ticket(None, 1, who(LEAD))["escalated"] is False


# ---- schedule
def test_working_hours_follow_the_building_time_zone():
    noon_utc = datetime(2026, 12, 28, 6, 30, tzinfo=timezone.utc)   # a Monday
    assert building_time(noon_utc, {"timezone": "Africa/Cairo"})[1] is True      # 08:30
    assert building_time(noon_utc, {"timezone": "Europe/London"})[1] is False    # 06:30
    local, _ = building_time(datetime(2026, 12, 28, 23, 0, tzinfo=timezone.utc), {"timezone": "Africa/Cairo"})
    assert local.isoweekday() == 2
    assert on_schedule(week(working=3), 2, True) == 3 and on_schedule(week(working=3), 2, False) is None


@pytest.mark.parametrize("hours,owner", [(ALWAYS_OPEN, HELPER), (CLOSED, LEAD)])
def test_the_ticket_goes_to_the_scheduled_person(store, hours, owner):
    store.members[7].append(LEAD)
    store.buildings[1] = hours
    store.schedule = week(working=HELPER, outside=LEAD)
    tickets.open_incident_tickets(None)
    assert store.tickets[1]["owner_user_id"] == owner


def test_a_scheduled_person_who_cannot_open_the_ticket_is_passed_over(store):
    store.buildings[1] = ALWAYS_OPEN
    store.schedule = week(working=HELPER)
    store.scopes[HELPER] = (Scope(2, None),)
    tickets.open_incident_tickets(None)
    assert store.tickets[1]["owner_user_id"] == DUTY


@pytest.mark.parametrize("case", ["empty slot", "removed member", "disabled"])
def test_the_schedule_falls_back_to_on_duty_now(store, case):
    store.buildings[1] = ALWAYS_OPEN
    store.schedule = week(working=None if case == "empty slot" else HELPER)
    if case == "removed member":
        store.members[7].remove(HELPER)
    if case == "disabled":
        store.active.discard(HELPER)
    tickets.open_incident_tickets(None)
    assert store.tickets[1]["owner_user_id"] == DUTY


# ---- rules by time of day
def rule(team_id, when="always"):
    return {"team_id": team_id, "building_id": None, "system_type_code": None, "min_severity": "info", "when": when}


def test_a_working_hours_rule_does_not_match_outside_them(store):
    assert pick_team([rule(1, "working")], 1, "HVAC", "critical", working=False) is None
    assert pick_team([rule(1), rule(2, "outside")], 1, "HVAC", "critical", working=False) == 2
    assert pick_team([rule(1), rule(2, "outside")], 1, "HVAC", "critical", working=True) == 1
    store.teams[8] = {**store.teams[7], "team_id": 8, "is_default": False}
    store.members[8] = []
    store.rules = [rule(8, "working")]
    store.buildings[1] = CLOSED
    tickets.open_incident_tickets(None)
    assert store.tickets[1]["team_id"] == 7


# ---- who edits the schedule
def day(user_id):
    return [{"weekday": 1, "working_user_id": user_id, "outside_user_id": None}]


def test_only_members_go_on_the_schedule_and_a_leaver_drops_off(teams_store):
    cur = teams_store.cursor()
    with pytest.raises(tickets.TeamError) as refused:
        tickets.save_team(cur, team(members=[2], schedule=day(3)), ADMIN)
    assert refused.value.status == 422
    i = tickets.save_team(cur, team(members=[2, 3], schedule=day(3)), ADMIN)
    assert tickets.list_teams(cur, ADMIN)[0]["schedule"] == day(3)
    tickets.update_team(cur, i, {"members": [2]}, ADMIN)
    assert teams_store.schedules[i] == []


def test_editing_the_schedule_needs_teams_manage_in_scope(teams_store):
    cur = teams_store.cursor()
    i = tickets.save_team(cur, team(members=[2]), ADMIN)
    for authz, status in ((actor("users.manage"), 403), (actor("teams.manage", scopes=(Scope(1, None),)), 404)):
        with pytest.raises(tickets.TeamError) as refused:
            tickets.update_team(cur, i, {"schedule": day(2)}, authz)
        assert refused.value.status == status
