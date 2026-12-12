"""The Chat box implementation (private): holds its dependencies and delegates to ``answers`` (the logic moved from
``app/api/chat_lite.py``). No behaviour of its own."""
from __future__ import annotations

from app.boxes.chat.impl import answers


class ChatImpl:
    def __init__(self, model, analytics, identity, *, use_llm_default: bool, db_errors: tuple, contract_version: str):
        self.model = model
        self.analytics = analytics
        self.identity = identity
        self.use_llm_default = use_llm_default
        self.db_errors = db_errors
        self._version = contract_version

    def suggested_questions(self, authorization=None) -> dict:
        return answers.suggested_questions(authorization)

    def answer(self, body, *, authorization=None, scoped_systems=None) -> dict:
        return answers.answer(body, analytics=self.analytics, model_provider=self.model,
                              use_llm_default=self.use_llm_default, identity=self.identity, db_errors=self.db_errors,
                              authorization=authorization, scoped_systems=scoped_systems)

    def health(self) -> dict:
        """Never raises; no I/O (Model and Analytics report their own health). Checks that the tool router is loaded."""
        try:
            ok = bool(answers.TOOL_ROUTER_PROMPT) and len(answers.OPERATIONAL_ANALYTICS_TOOLS) == 2
            message = "tool router ready" if ok else "tool router incomplete"
        except Exception as exc:
            ok, message = False, type(exc).__name__
        return {"box": "chat", "status": "ok" if ok else "down", "contract_version": self._version,
                "checks": [{"name": "tool_router", "ok": ok, "latency_ms": None, "message": message}]}
