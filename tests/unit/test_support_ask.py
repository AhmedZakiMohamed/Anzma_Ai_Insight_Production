"""\"Ask Anzma\": the message goes to the configured address, and a failure is told to the person."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import support_api


class _Db:
    def connection(self):
        raise RuntimeError("no database")   # the audit row is best effort


def _client(monkeypatch, address: str, sent: list):
    monkeypatch.setattr(support_api.identity, "mail_settings",
                        lambda: SimpleNamespace(support_email=address, frontend_url="https://client.test/console"))
    monkeypatch.setattr(support_api.identity, "send_plain_email",
                        lambda recipient, subject, text, settings: sent.append((recipient, subject, text)))
    app = FastAPI()

    @app.middleware("http")
    async def user(request, call_next):
        request.state.principal = SimpleNamespace(kind="user", user_id=7, email="boss@client.test")
        return await call_next(request)

    app.include_router(support_api.create_router(_Db()))
    return TestClient(app)


BODY = {"kind": "visit", "subject": "Chiller alarm", "message": "Please visit.", "visit_date": "2027-01-10"}


def test_a_visit_request_reaches_anzma(monkeypatch):
    sent: list = []
    assert _client(monkeypatch, "support@anzma.test", sent).post("/support/ask", json=BODY).status_code == 200
    (recipient, subject, text), = sent
    assert recipient == "support@anzma.test" and subject == "[Visit request] Chiller alarm"
    assert "boss@client.test" in text and "2027-01-10" in text


@pytest.mark.parametrize("address, body, status", [
    ("", BODY, 503),
    ("support@anzma.test", {**BODY, "subject": "a\r\nBcc: x@y.z"}, 422),
])
def test_nothing_is_sent(monkeypatch, address, body, status):
    sent: list = []
    assert _client(monkeypatch, address, sent).post("/support/ask", json=body).status_code == status
    assert not sent
