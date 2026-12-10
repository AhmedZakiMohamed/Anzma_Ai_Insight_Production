"""Fake Model box (ModelAPI) for tests of other boxes and for the contract test: no provider, no network."""
from __future__ import annotations

from app.boxes.model.api import ModelReply

CONTRACT_VERSION = "1.0.0"


class FakeModel:
    """Answers with ``reply`` (a ModelReply) and records every call. ``fail_with`` (a ModelError) is raised instead,
    as the real box raises its typed outcomes; ``down=True`` also makes health() report down."""

    model = "fake-model"

    def __init__(self, reply: ModelReply | None = None, fail_with: Exception | None = None, down: bool = False):
        self.reply, self.fail_with, self.down, self.calls = reply or ModelReply(), fail_with, down, []

    def complete(self, *, messages, tools=None, response_format=None, options=None) -> ModelReply:
        self.calls.append({"messages": messages, "tools": tools, "response_format": response_format,
                           "options": options})
        if self.fail_with is not None:
            raise self.fail_with
        return self.reply

    def health(self) -> dict:
        return {"box": "model", "status": "down" if self.down else "ok", "contract_version": CONTRACT_VERSION,
                "checks": [{"name": "provider", "ok": not self.down, "latency_ms": None, "message": "fake"}]}
