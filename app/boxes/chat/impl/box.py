"""The Chat box implementation (private): holds its dependencies and delegates to ``answers`` (the router chat, the logic moved
from ``app/api/chat_lite.py``) or, with CHAT_MODE=conversation, to ``conversation`` (the model writes the reply from verified tool
results). No behaviour of its own."""
from __future__ import annotations

from app.boxes.chat.errors import ChatInvalid, ChatScopeRequired, ChatUnavailable
from app.boxes.chat.impl import access, answers, control_policy, conversation, ticket_tools, tool_router


class ChatImpl:
    def __init__(self, model, analytics, identity, *, use_llm_default: bool, db_errors: tuple, contract_version: str,
                 mode: str = "router", discovery=None, source_status=None, tickets=None, incident=None):
        self.mode = mode          # CHAT_MODE: "router" (original, default and rollback) | "conversation"
        self.model = model
        self.analytics = analytics
        self.identity = identity
        self.use_llm_default = use_llm_default
        self.db_errors = db_errors
        self._version = contract_version
        self.discovery, self.source_status = discovery, source_status
        self.tickets, self.incident = tickets, incident

    def suggested_questions(self, authorization=None) -> dict:
        return answers.suggested_questions(authorization)

    def answer(self, body, *, authorization=None, scoped_systems=None) -> dict:
        if control_policy.is_control_request(body.message):       # read-only: refused before any model, tool or read
            return self._refuse_control(body)
        if (reply := self._tickets(body, authorization)) is not None:      # a clear ticket question needs no model, in either mode
            return reply
        if self.mode == "conversation":
            if not body.message.strip():
                raise ChatInvalid("message is required")
            if answers.is_discovery_question(body.message, self.discovery, self.source_status):
                return self._discovery(body, authorization)          # keyword-routed like router mode, never the model
            use_llm = self.use_llm_default if body.use_llm is None else body.use_llm
            kwargs = dict(analytics=self.analytics, identity=self.identity, db_errors=self.db_errors, authorization=authorization)
            if self.model is not None and use_llm:
                return conversation.respond(body, model=self.model, tickets=self.tickets, incident=self.incident, **kwargs)
            return conversation.respond_without_model(body, **kwargs)
        return answers.answer(body, analytics=self.analytics, model_provider=self.model,
                              use_llm_default=self.use_llm_default, identity=self.identity, db_errors=self.db_errors,
                              authorization=authorization, scoped_systems=scoped_systems, discovery=self.discovery,
                              source_status=self.source_status)

    def _tickets(self, body, authorization) -> dict | None:
        tool = ticket_tools.intent(body.message, body.session_state) if self.tickets is not None else None
        if tool is None:
            return None
        lang, mode = answers._lang(body.message), "verified"
        try:
            reply = ticket_tools.run(tool, text=body.message, lang=lang, building=body.building_code, state=body.session_state,
                                     tickets=self.tickets, incident=self.incident, analytics=self.analytics, authorization=authorization)
        except access.AccessDenied:
            reply, mode = answers._reply(ticket_tools.DENIED[lang], lang, "RULES", False, sufficient=False), "clarification"
        except self.db_errors as exc:
            raise ChatUnavailable("Database unavailable") from exc
        if reply is None:
            return None
        if self.mode == "conversation":
            reply["grounding"] = {**reply["grounding"], "mode": mode}
        if "session_state" not in reply and isinstance(body.session_state, dict) and body.session_state:
            reply["session_state"] = body.session_state
        return reply

    def _discovery(self, body, authorization) -> dict:
        try:
            reply = answers.answer(body.model_copy(update={"use_llm": False}), analytics=self.analytics, model_provider=None,
                                   use_llm_default=False, identity=self.identity, db_errors=self.db_errors,
                                   authorization=authorization, discovery=self.discovery, source_status=self.source_status)
            reply["grounding"] = {**reply["grounding"], "mode": "verified"}
        except ChatScopeRequired:
            lang = answers._lang(body.message)
            reply = answers._reply(answers.SCOPE_DENIED[lang], lang, "DETERMINISTIC_ANALYTICS", False, sufficient=False)
            reply["grounding"] = {"passed": False, "mode": "clarification"}
        if isinstance(body.session_state, dict) and body.session_state:
            reply["session_state"] = body.session_state
        return reply

    def _refuse_control(self, body) -> dict:
        lang = answers._lang(body.message)
        extra = {"session_state": body.session_state} if isinstance(body.session_state, dict) and body.session_state else None
        reply = answers._reply(control_policy.REFUSAL[lang], lang, "RULES", True, [], True, extra=extra)
        if self.mode == "conversation":
            reply["grounding"] = {"passed": True, "mode": "clarification"}
        return reply

    def health(self) -> dict:
        """Never raises; no I/O (Model and Analytics report their own health). Checks that the tool router is loaded."""
        try:
            ok = bool(tool_router.ROUTER_PROMPT) and len(tool_router.REGISTRY) == 6
            message = "tool router ready" if ok else "tool router incomplete"
            if self.mode == "conversation":
                from app.boxes.chat.impl import context, tool_outcomes
                ok = ok and bool(context.SYSTEM_PROMPT) and len(tool_outcomes.CONVERSATION_SPECS) == 12
                message = "conversation prompts and tools ready" if ok else "conversation layer incomplete"
        except Exception as exc:
            ok, message = False, type(exc).__name__
        return {"box": "chat", "status": "ok" if ok else "down", "contract_version": self._version,
                "checks": [{"name": "tool_router", "ok": ok, "latency_ms": None, "message": message}]}
