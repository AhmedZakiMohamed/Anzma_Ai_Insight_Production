"""Ticket timer and email sending (tickets PLAN task 3). No database, fake transport, fixed clock."""
from __future__ import annotations

from datetime import timedelta

import pytest

from app.boxes.config.api import MailConfigurationError, MailSettings
from app.boxes.identity.api import Scope
from app.boxes.identity.impl.email_service import email_service
from app.boxes.identity.api import rbac
from app.boxes.tickets import api as tickets
from test_ticket_lifecycle import BOSS, DUTY, HELPER, LEAD, NOW, Conn, store, who  # noqa: F401  (store is a fixture)

DUE = NOW + timedelta(hours=4)
ENV = {"MAIL_HOST": "smtp.example.test", "MAIL_PORT": "587", "MAIL_FROM_EMAIL": "no-reply@example.test",
       "FRONTEND_URL": "https://insight.example.test"}


class Transport:
    def __init__(self):
        self.sent, self.fail = [], False

    def send(self, message, settings):
        if self.fail:
            raise OSError("down")
        self.sent.append(message)

    def to(self):
        return [(m["To"], m["Subject"].split(":")[0]) for m in self.sent]


@pytest.fixture
def mail(store, monkeypatch):
    transport = Transport()
    store.scopes = {}
    monkeypatch.setattr(email_service, "transport", transport)
    monkeypatch.setattr(email_service, "settings", lambda: MailSettings.from_env(ENV))
    monkeypatch.setattr(rbac, "load_authorization",
                        lambda cur, user_id: who(user_id, scopes=store.scopes.get(user_id, (Scope(None, None),))))
    return transport


def tick(now=NOW):
    tickets.tick(Conn, now)


def open_ticket(store):
    """One incident ticket, created at NOW, due four hours later."""
    tickets.open_incident_tickets(None)
    store.tickets[1]["due_at"] = DUE
    return 1


def test_new_ticket_is_mailed_to_the_owner_in_building_time_with_a_link(store, mail):
    tick()
    assert mail.to() == [("u3@x.test", "Assigned")]
    body = mail.sent[0].get_content()
    assert "Open:      https://insight.example.test/tickets?ticket=1" in body
    assert "EET" in body and "UTC" not in body
    tick()
    assert len(mail.sent) == 1


def test_failed_send_retries_three_times_then_not_sent(store, mail):
    ticket = open_ticket(store)
    mail.fail = True
    for _ in range(6):
        tick()
    assert (store.emails[0]["attempts"], store.emails[0]["status"]) == (4, "failed")
    assert tickets.get_ticket(None, ticket, who(LEAD))["email_not_sent"] is True


def test_missing_smtp_settings_use_no_retries(store, mail, monkeypatch):
    ticket = open_ticket(store)

    def missing():
        raise MailConfigurationError("MAIL_HOST is required")

    monkeypatch.setattr(email_service, "settings", missing)
    for _ in range(6):
        tick()
    assert store.emails[0]["attempts"] == 0 and tickets.get_ticket(None, ticket, who(LEAD))["email_not_sent"] is True
    monkeypatch.setattr(email_service, "settings", lambda: MailSettings.from_env(ENV))
    tick()
    assert len(mail.sent) == 1 and tickets.get_ticket(None, ticket, who(LEAD))["email_not_sent"] is False


def test_warning_and_due_sent_once(store, mail):
    open_ticket(store)
    tick(DUE - timedelta(minutes=16))
    mail.sent.clear()
    tick(DUE - timedelta(minutes=15))
    tick(DUE - timedelta(minutes=14))
    assert mail.to() == [("u3@x.test", "Due soon")]
    mail.sent.clear()
    tick(DUE)
    tick(DUE + timedelta(minutes=1))
    assert mail.to() == [("u3@x.test", "Due now"), ("u2@x.test", "Due now")]


def test_recipient_outside_scope_gets_nothing(store, mail):
    ticket = open_ticket(store)
    store.scopes[DUTY] = (Scope(2, None),)
    tick()
    tick()
    assert mail.sent == [] and store.emails[0]["status"] == "skipped"
    assert tickets.get_ticket(None, ticket, who(LEAD))["email_not_sent"] is False


def test_two_ticks_at_once_send_one_email(store, mail):
    open_ticket(store)
    send = mail.send

    def send_and_tick_again(message, settings):
        mail.send = send        # the second tick runs while the first is inside SMTP
        store.emails[0]["status"], before = "locked", store.emails[0]["status"]   # SKIP LOCKED
        tick()
        store.emails[0]["status"] = before
        send(message, settings)

    mail.send = send_and_tick_again
    tick()
    assert len(mail.sent) == 1


def test_ticket_actions_mail_the_right_people(store, mail):
    ticket = open_ticket(store)
    tick()

    def after(action):
        mail.sent.clear()
        action()
        tick()
        return sorted(mail.to())

    assert after(lambda: tickets.assign(None, ticket, DUTY, [], who(LEAD))) == []
    assert after(lambda: tickets.assign(None, ticket, DUTY, [HELPER], who(LEAD))) == [("u4@x.test", "Assigned")]
    assert after(lambda: tickets.assign(None, ticket, HELPER, [DUTY], who(LEAD))) == [
        ("u3@x.test", "Assigned"), ("u4@x.test", "Assigned")]
    assert after(lambda: tickets.add_message(None, ticket, "question", "which belt?", who(HELPER))) == [
        ("u2@x.test", "Question")]
    assert after(lambda: tickets.add_message(None, ticket, "answer", "B40", who(LEAD))) == [("u4@x.test", "Answer")]
    store.teams[7]["manager_user_id"] = BOSS
    assert after(lambda: tickets.resolve(None, ticket, "new belt", who(HELPER))) == [
        ("u1@x.test", "Please check"), ("u2@x.test", "Please check")]
    assert after(lambda: tickets.confirm(None, ticket, True, "", who(BOSS), resolve_incident=lambda i: None)) == [
        ("u1@x.test", "Solved"), ("u2@x.test", "Solved")]
    body = mail.sent[0].get_content()
    assert "Dear u2 and u1," in body and "Solved by: u4 (u4@x.test)" in body and "Reason:    new belt" in body
    assert after(lambda: tickets.reopen(None, ticket, "still noisy", who(LEAD))) == [
        ("u3@x.test", "Reopened"), ("u4@x.test", "Reopened")]
