"""Public contract of the Chat box (docs/BLACK_BOX_ARCHITECTURE.md section 2.8). The only module other code may import.

Question -> typed tool routing (R3-11) -> grounded answer. Chat runs no SQL: the two typed analyses go through the Analytics
API (``execute``) and the deterministic fallbacks kept by O2 through the Analytics box's transitional ``chat_reads()``. The
model only picks one of the two bounded tools (``ModelAPI.complete`` with the versioned router prompt and the Model box's
``chat_tool_router`` options); a model failure falls back deterministically and says so. ``Refused`` is not emitted.
Typed errors are in ``errors.py`` and re-exported here. ``health()`` is plain data and never raises.

Discovery: one typed, read-only tool ``discovery_assets_and_gaps`` (``impl/discovery_tool.py``; parameters source_code?, view
summary | gaps, limit 1..100) answers from the same merged tree per building as the dashboard, with run evidence; routed only by the whole
word discover / discovery (no model; door and offline analyses keep their questions), ``sources.view`` + building-wide scope, "insufficient
data" with no run, NOT verified unless Discovery's ``source_health`` says healthy; no vendor paths; vendor text is data fields only.

Known violation kept (doc section 4, O2): the playbook answer imports the Alerts api (``recommendations``, ``alert_config``);
the authorized-building lookup is the Identity box's ``building_codes`` (step 11; the Chat -> DB edge is gone).
"""
from __future__ import annotations

from typing import Any, Callable, Protocol, Sequence

from pydantic import BaseModel, Field

from app.boxes.analytics.api import AnalyticsAPI, ChatReads
from app.boxes.chat.errors import ChatError, ChatInvalid, ChatScopeRequired, ChatUnavailable  # noqa: F401  (re-exported)
from app.boxes.identity.api import IdentityAPI
from app.boxes.model.api import ModelAPI

CONTRACT_VERSION = "2.2.0"   # 2.2.0: ticket tools, chat_box(tickets=, incident=), optional request_draft in the answer (MINOR, additive). 2.1.0: chat_box(mode=) CHAT_MODE router|conversation; history bounded; grounding.mode (MINOR). 2.0.0: the discovery answer comes from the merged building tree; view tree_top and the classification fields removed, summary columns changed (MAJOR). 1.1.0 (slice 4): answer source DISCOVERY (discovery_assets_and_gaps) and the optional chat_box discovery= / source_status= (MINOR, additive)


class ChatIn(BaseModel):
    """The POST /chat request body (moved unchanged from the router; FastAPI validates it at the edge)."""
    message: str = Field(..., min_length=2, max_length=1000)
    building_code: str | None = Field(default=None, min_length=1, max_length=64)
    hours: int | None = Field(default=None, ge=1, le=168)
    use_llm: bool | None = None
    # conversation context only (never a fact source): the box keeps the last 12 user/assistant messages (6 exchanges)
    history: list[dict[str, str]] = Field(default_factory=list, max_length=100)
    session_state: dict[str, Any] | None = Field(default=None)


class ChatAPI(Protocol):
    def suggested_questions(self, authorization: Any = None) -> dict:
        """{"questions", "extra", "intents"}; a restricted ``authorization`` gets only the questions its scope can answer."""

    def answer(self, body: ChatIn, *, authorization: Any = None, scoped_systems: Sequence[str] | None = None) -> dict:
        """One answer in the widget's shape (answer, language, source, grounding, sources, data_sufficient, window, ...).
        ``authorization``: the caller's rbac Authorization (None = auth off / deployment token). ``scoped_systems``: the
        systems the access check allowed for this request (None = all of the user's scope systems). Raises ChatInvalid,
        ChatScopeRequired, ChatUnavailable."""

    def health(self) -> dict:
        """Plain data, never raises: {"box": "chat", "status", "contract_version", "checks"}."""


class ChatAnalytics(AnalyticsAPI, ChatReads, Protocol):
    """What Chat needs from the Analytics box: the stable API plus the transitional ``chat_reads()`` (O2)."""


def chat_box(model: ModelAPI | None, analytics: ChatAnalytics, *, identity: IdentityAPI, use_llm_default: bool,
             db_errors: tuple[type[BaseException], ...] = (), mode: str = "router", discovery: Any = None,
             source_status: Callable[..., list[dict]] | None = None, tickets: Any = None,
             incident: Callable[[int], dict] | None = None) -> ChatAPI:
    """The real implementation. ``model`` None = deterministic only. ``db_errors``: the DB box's error classes (the Container
    passes ``OPERATIONAL_ERRORS`` + ``DbUnavailable``); Chat may not import the DB box, so it is told what a database
    failure looks like and turns it into ChatUnavailable. ``discovery`` (the Discovery API; only its read methods are called) and
    ``source_status`` (Ingestion's ``source_status``) are handed in by the Container because Chat may not import those boxes;
    either None = the discovery tool is off. ``tickets`` (the Tickets box's ``ticket_reads``, read-only) and ``incident`` (the Alerts
    box's ``get_incident``) are handed in the same way; ``tickets`` None = the ticket tools are off.
    ``mode`` (Config ``CHAT_MODE``): ``router`` = the original keyword/tool-router
    chat (default; also the instant rollback); ``conversation`` = the model writes the reply from validated tool results and a
    code-enforced grounding verifier (docs/CHAT_CONVERSATION.md)."""
    from app.boxes.chat.impl.box import ChatImpl   # lazy: impl imports the DTOs above
    if mode not in ("router", "conversation"):
        raise ValueError("chat mode must be router or conversation")
    return ChatImpl(model, analytics, identity, use_llm_default=use_llm_default, db_errors=tuple(db_errors),
                    contract_version=CONTRACT_VERSION, mode=mode, discovery=discovery, source_status=source_status,
                    tickets=tickets, incident=incident)
