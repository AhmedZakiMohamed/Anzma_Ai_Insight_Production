"""Fake Chat box (ChatAPI) for tests of routers and the shell, and for the contract test: no model, no analytics.

It keeps the real box's input rule (a blank message is ChatInvalid) and its plain-data health; everything else answers with
the scripted ``reply``."""
from __future__ import annotations

from app.boxes.chat.errors import ChatInvalid

CONTRACT_VERSION = "2.0.0"
QUESTIONS = ["Which doors opened after hours from 2026-11-01 to 2026-11-07?"]


class FakeChat:
    """Records every call. ``fail_with`` is raised instead of answering; ``down=True`` makes health() report down."""

    def __init__(self, reply: dict | None = None, *, fail_with: Exception | None = None, down: bool = False):
        self.reply = reply if reply is not None else {"answer": "fake", "language": "en", "source": "RULES",
                                                      "grounding": {"passed": False}, "sources": [],
                                                      "data_sufficient": False, "window": None}
        self.fail_with, self.down, self.calls = fail_with, down, []

    def suggested_questions(self, authorization=None) -> dict:
        self.calls.append(("suggested_questions", authorization))
        return {"questions": list(QUESTIONS), "extra": [], "intents": ["grounded_db_questions"]}

    def answer(self, body, *, authorization=None, scoped_systems=None) -> dict:
        self.calls.append(("answer", body.message, authorization, scoped_systems))
        if not body.message.strip():
            raise ChatInvalid("message is required")
        if self.fail_with is not None:
            raise self.fail_with
        return dict(self.reply)

    def health(self) -> dict:
        return {"box": "chat", "status": "down" if self.down else "ok", "contract_version": CONTRACT_VERSION,
                "checks": [{"name": "tool_router", "ok": not self.down, "latency_ms": None, "message": "fake"}]}
