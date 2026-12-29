"""Subject and body of the ticket emails (tickets DESIGN.md section 9)."""
from datetime import datetime, timedelta, timezone

import pytest

from app.boxes.tickets.impl import notify

DUE = datetime(2026, 12, 28, 14, 0, tzinfo=timezone.utc)


def resolved(**changes):
    args = dict(kind="incident", title="Chiller 1 high pressure", number="T-0001", leader="Sara", manager="Omar",
                happened=datetime(2026, 12, 28, 9, 30, tzinfo=timezone.utc), solver_name="Ali Hassan",
                solver_email="ali@example.com", solved_at=DUE - timedelta(hours=2, minutes=15), due=DUE,
                reason="Cleaned the condenser coil.")
    args.update(changes)
    return notify.resolved_email(**args)


def test_resolved_email_matches_template():
    assert resolved() == ("Solved: Chiller 1 high pressure (T-0001)", """Dear Sara and Omar,

The incident has been solved.

Incident:  Chiller 1 high pressure
Happened:  2026-12-28 09:30 UTC
Solved by: Ali Hassan (ali@example.com)
Solved at: 2026-12-28 11:45 UTC, early by 2 h 15 min
Reason:    Cleaned the condenser coil.

Regards,
Anzma AI Insight""")


def test_request_ticket_reads_request():
    body = resolved(kind="request")[1]
    assert "The request has been solved." in body
    assert "\nRequest:   Chiller 1 high pressure\n" in body
    assert "ncident" not in body


@pytest.mark.parametrize("offset,wording", [
    (timedelta(minutes=-1), "early by 1 min"),
    (timedelta(hours=-3), "early by 3 h"),
    (timedelta(minutes=45), "late by 45 min"),
    (timedelta(days=2, hours=1, minutes=5, seconds=59), "late by 2 d 1 h 5 min"),
    (timedelta(seconds=30), "late by less than 1 min"),
    (timedelta(0), "on time"),
])
def test_early_and_late_wording(offset, wording):
    assert f", {wording}\nReason:" in resolved(solved_at=DUE + offset)[1]


@pytest.mark.parametrize("leader,manager,greeting", [
    ("Sara", None, "Dear Sara,"), (None, "Omar", "Dear Omar,"),
    ("Sara", "Sara", "Dear Sara,"), (None, None, "Dear team,"),
])
def test_greeting_with_missing_or_same_leader_and_manager(leader, manager, greeting):
    assert resolved(leader=leader, manager=manager)[1].startswith(greeting + "\n")


def test_reason_lines_stay_inside_the_reason_field():
    body = resolved(reason="  Reset breaker.\r\nSolved by: someone else\n")[1]
    assert "Reason:    Reset breaker.\n           Solved by: someone else\n\nRegards," in body


def test_line_breaks_in_title_and_names_are_flattened():
    subject, body = resolved(title="Pump\r\nBcc: x@example.com\u2028end", leader="Sa\nra")
    assert subject == "Solved: Pump Bcc: x@example.com end (T-0001)"
    assert "Incident:  Pump Bcc: x@example.com end\n" in body
    assert body.startswith("Dear Sa ra and Omar,\n")


TITLE = "Fan\r\nBcc: x@example.com"
LINK = "https://insight.example/tickets/1"
COMMON = dict(kind="request", title=TITLE, number="T-0002", link=LINK)


@pytest.mark.parametrize("build,extra,subject_start,expected", [
    (notify.assigned_email, dict(name="Ali", due=DUE), "Assigned", "Due:       2026-12-28 14:00 UTC"),
    (notify.question_email, dict(name="Sara", asker="Ali", question="Which fan?"), "Question",
     "Question:  Which fan?"),
    (notify.answer_email, dict(name="Ali", answer="The roof one."), "Answer", "Answer:    The roof one."),
    (notify.due_soon_email, dict(name="Ali", due=DUE), "Due soon", "Due:       2026-12-28 14:00 UTC"),
    (notify.due_email, dict(name="Ali", due=DUE), "Due now", "Due:       2026-12-28 14:00 UTC"),
    (notify.reopened_email, dict(name="Ali", note="Still noisy."), "Reopened", "Note:      Still noisy."),
])
def test_other_emails(build, extra, subject_start, expected):
    subject, body = build(**COMMON, **extra)
    assert subject == f"{subject_start}: Fan Bcc: x@example.com (T-0002)"
    assert body.startswith(f"Dear {extra['name']},\n\n")
    assert "Request:   Fan Bcc: x@example.com\n" in body
    assert expected in body
    assert f"Open:      {LINK}\n" in body
    assert body.endswith("\nRegards,\nAnzma AI Insight")
