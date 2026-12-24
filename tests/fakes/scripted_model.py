"""A scripted Model box for conversation tests: returns the next scripted reply of a list on each ``complete`` call (the last one
repeats) and records every request. A reply may be a ModelReply, plain text (a text-only reply), ``("tool", name, args)`` or an
exception instance to raise. A callable is called with the request and returns any of those."""
from __future__ import annotations

import copy

from app.boxes.model.api import ModelReply, ToolCall


def text(content: str) -> ModelReply:
    return ModelReply(content=content)


def tool(name: str, **arguments) -> ModelReply:
    return ModelReply(tool_calls=(ToolCall(name, arguments),))


class ScriptedModel:
    model = "scripted"

    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def complete(self, *, messages, tools=None, response_format=None, options=None) -> ModelReply:
        self.calls.append({"messages": copy.deepcopy(messages), "tools": copy.deepcopy(tools), "options": dict(options or {})})
        index = min(len(self.calls) - 1, len(self.replies) - 1)
        item = self.replies[index]
        if callable(item):
            item = item(self.calls[-1])
        if isinstance(item, Exception):
            raise item
        if isinstance(item, str):
            return ModelReply(content=item)
        return item

    def health(self) -> dict:
        return {"box": "model", "status": "ok", "contract_version": "1.3.0",
                "checks": [{"name": "provider", "ok": True, "latency_ms": None, "message": "scripted"}]}
