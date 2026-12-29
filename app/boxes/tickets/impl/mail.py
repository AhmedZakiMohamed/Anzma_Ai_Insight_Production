"""Ticket emails (DESIGN.md section 9): an outbox the ticket actions write to, and the timer that sends it. ``notify`` holds the text.

An email is rendered when it is sent, so it goes out only if its reader still sees the ticket's building and system."""
from __future__ import annotations

import logging
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from uuid import uuid4
from zoneinfo import ZoneInfo

from app.boxes.config.api import BUILDING_TIMEZONE, MailConfigurationError
from app.boxes.db import api as da
from app.boxes.identity import api as identity
from app.boxes.tickets.impl import notify

log = logging.getLogger("anzma.tickets.mail")
DUE_SOON = timedelta(minutes=15)
ATTEMPTS = 4   # the first try and 3 retries, one per tick


def queue(cur, ticket_id: int, kind: str, user_ids, actor: int | None, note: str = "", *,
          event: str | None = None, now: datetime | None = None) -> None:
    """``event``: what makes this email different from an earlier one of the same kind to the same person."""
    now = now or datetime.now(timezone.utc)
    for user_id in dict.fromkeys(u for u in user_ids if u is not None):
        da.insert_ticket_email(cur, ticket_id, kind, user_id, event or uuid4().hex, note, actor, now)


def _sees(cur, user_id: int, row: dict) -> bool:
    access = identity.rbac.load_authorization(cur, user_id).for_permissions(["tickets.view"])
    return access.allows_scope(row["building_id"], row["system_type_code"])


def _escalate(cur, row: dict, now: datetime) -> None:
    """Once per ticket (``escalated_at``). No active manager who sees the ticket = not escalated, tried again next tick."""
    manager = row["manager_user_id"]
    if manager is None or row["escalated_at"] or now < row["due_at"] + timedelta(hours=row["escalate_after_hours"]):
        return
    if not any(p["active"] for p in da.team_people(cur, [manager])) or not _sees(cur, manager, row):
        return
    if da.mark_ticket_escalated(cur, row["ticket_id"], now):
        da.insert_ticket_history(cur, row["ticket_id"], "escalated", "", None)
        queue(cur, row["ticket_id"], "escalated", [manager], None, event="escalation", now=now)


def _queue_due(cur, now: datetime) -> None:
    # shortcut: reads every ticket each tick; filter in SQL past a few thousand
    for row in da.ticket_rows(cur, None):
        if row["status"] == "resolved" or now < row["due_at"] - DUE_SOON:
            continue
        kind, told = "due_soon", [row["owner_user_id"]]
        if now >= row["due_at"]:
            kind, told = "due", [row["owner_user_id"], row["leader_user_id"]]
        queue(cur, row["ticket_id"], kind, told, None, event=row["due_at"].isoformat(), now=now)
        if kind == "due":
            _escalate(cur, row, now)


def _zone(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or BUILDING_TIMEZONE)
    except (KeyError, ValueError):
        return ZoneInfo(BUILDING_TIMEZONE)


def _render(cur, email: dict, now: datetime, frontend_url: str) -> tuple[str, str, str] | None:
    """(address, subject, body), or None when this email should no longer go."""
    row = next(iter(da.ticket_rows(cur, None, ticket_id=email["ticket_id"])), None)
    if row is None:
        return None
    kind, resolved = email["kind"], row["status"] == "resolved"
    if (kind in ("due_soon", "due", "escalated") and resolved) or (kind == "due_soon" and now >= row["due_at"]):
        return None
    wanted = [email["recipient_user_id"], email["actor_user_id"], row["leader_user_id"], row["manager_user_id"]]
    people = {p["user_id"]: p for p in da.team_people(cur, [u for u in wanted if u is not None])}
    reader = people.get(email["recipient_user_id"])
    if reader is None or not _sees(cur, email["recipient_user_id"], row):
        return None

    zone = _zone(row["building_timezone"])
    due = row["due_at"].astimezone(zone)
    name, note = reader["display_name"], email["note"]
    head = (row["kind"], row["title"], f"T-{row['ticket_id']:04d}")
    link = f"{frontend_url}/tickets?ticket={row['ticket_id']}"
    actor = people.get(email["actor_user_id"], {"display_name": "Someone", "email": ""})
    if kind == "resolved":
        leader, manager = (people.get(row[k], {}).get("display_name") for k in ("leader_user_id", "manager_user_id"))
        happened = (row["incident_at"] or row["created_at"]).astimezone(zone)
        subject, body = notify.resolved_email(*head, leader, manager, happened, actor["display_name"], actor["email"],
                                              email["created_at"].astimezone(zone), due, note)
    elif kind == "question":
        subject, body = notify.question_email(*head, name, actor["display_name"], note, link)
    elif kind == "answer":
        subject, body = notify.answer_email(*head, name, note, link)
    elif kind == "reopened":
        subject, body = notify.reopened_email(*head, name, note, link)
    else:
        build = {"assigned": notify.assigned_email, "due_soon": notify.due_soon_email, "due": notify.due_email,
                 "escalated": notify.escalated_email}[kind]
        subject, body = build(*head, name, due, link)
    return reader["email"], subject, body


@contextmanager
def _transaction(connect):
    conn = connect()
    try:
        with conn.cursor() as cur:
            yield cur
        conn.commit()
    finally:
        conn.close()   # closing drops whatever was not committed


def tick(connect, now: datetime) -> None:
    """Open tickets for new incidents, queue the due warnings, send what is waiting. ``connect`` returns a DB connection.
    Safe to run twice at once: the database keeps one ticket per incident, one row per email and one sender per row."""
    from app.boxes.tickets.impl.tickets import open_incident_tickets   # lazy: tickets imports queue from here

    with _transaction(connect) as cur:
        open_incident_tickets(cur)
        _queue_due(cur, now)
    try:
        settings = identity.mail_settings()
    except MailConfigurationError as exc:
        with _transaction(connect) as cur:
            da.block_ticket_emails(cur)
        log.warning("ticket emails not sent: %s", exc)
        return
    with _transaction(connect) as cur:
        waiting = da.pending_ticket_emails(cur)
    for item in waiting:
        with _transaction(connect) as cur:
            _send(cur, item, now, settings)


def _send(cur, item: dict, now: datetime, settings) -> None:
    email = da.claim_ticket_email(cur, item["email_id"], item["attempts"])
    if email is None:
        return
    message = _render(cur, email, now, settings.frontend_url)
    if message is None:
        da.finish_ticket_email(cur, item["email_id"], "skipped", item["attempts"])
        return
    attempts = item["attempts"] + 1
    try:
        identity.send_plain_email(*message, settings=settings)
    except Exception as exc:   # any failure counts as an attempt; no address or server text in the log
        log.warning("ticket email %s not sent (%s), attempt %s", item["email_id"], type(exc).__name__, attempts)
        da.finish_ticket_email(cur, item["email_id"], "failed" if attempts >= ATTEMPTS else "unsent", attempts)
    else:
        da.finish_ticket_email(cur, item["email_id"], "sent", attempts, now)
