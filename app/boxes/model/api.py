"""Public contract of the Model box (docs/BLACK_BOX_ARCHITECTURE.md section 2.3). The only module other code may import.

Provider-neutral chat completion: ``complete()`` returns a ``ModelReply`` (the Ok outcome) or raises a typed
``ModelError`` (Unavailable / Timeout / Malformed; ``ModelRefused`` exists but is never emitted). Provider-specific code
(Ollama today) lives in ``impl/``; ``model_box()`` picks it from ``ModelSettings.provider`` (env ``MODEL_PROVIDER``).
Prompts are versioned text files in ``prompts/`` read with ``load_prompt()``; provider tuning per purpose is a named profile
read with ``model_options()`` (G-56), so callers do not carry vendor options.
"""
from __future__ import annotations

import re
from urllib.parse import urlparse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from app.boxes.config.api import ModelSettings
from app.boxes.model.errors import (ModelError, ModelMalformed, ModelRefused, ModelTimeout,  # noqa: F401  (re-exported)
                                    ModelUnavailable, UnknownProvider)

CONTRACT_VERSION = "1.3.0"   # 1.3.0: chat_tool_step / chat_answer options profiles + chat_assistant prompts (conversation chat, MINOR); 1.2.0: UnknownOption + option allowlist (MINOR, G-78); 1.1.0: model_options() added (MINOR, step 16)
PROVIDERS = ("ollama",)
_PROMPTS = Path(__file__).resolve().parent / "prompts"
# Provider options per purpose (G-56; values moved unchanged from chat_lite in step 16). Ollama's names: the Ollama provider
# sends keep_alive at the request top level. Key order is kept: it is the order of the JSON request body.
_OPTIONS = {
    "chat_tool_router": {"temperature": 0, "num_ctx": 4096, "num_predict": 120, "keep_alive": "30m"},
    # Conversation chat (CHAT_MODE=conversation): the step that decides "answer in words or call a tool" is deterministic;
    # the step that writes the final reply from verified tool results gets a little temperature for natural wording.
    "chat_tool_step": {"temperature": 0, "num_ctx": 8192, "num_predict": 450, "keep_alive": "30m"},
    "chat_answer": {"temperature": 0.2, "num_ctx": 8192, "num_predict": 450, "keep_alive": "30m"},
}


@dataclass(frozen=True)
class ToolCall:
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ModelReply:
    content: str = ""
    tool_calls: tuple[ToolCall, ...] = ()
    prompt_tokens: int | None = None


class ModelAPI(Protocol):
    """Small chat-completion port; ``impl/`` translates it to the vendor API."""

    def complete(self, *, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None,
                 response_format: str | dict[str, Any] | None = None,
                 options: dict[str, Any] | None = None) -> ModelReply:
        """``options`` = provider tuning, passed through as given (Ollama: temperature, num_ctx, num_predict, and
        keep_alive, which the Ollama provider sends at the top level of the request). Raises ModelError subclasses."""

    def health(self) -> dict:
        """Plain data, never raises, never a generation: {"box": "model", "status", "contract_version", "checks"}."""


def model_box(settings: ModelSettings) -> ModelAPI:
    """The real implementation chosen by ``settings.provider`` (MODEL_PROVIDER, default "ollama")."""
    provider = (settings.provider or "").strip().lower()
    if provider == "ollama":
        from app.boxes.model.impl.ollama import OllamaProvider   # lazy: impl imports the DTOs above
        parsed = urlparse(settings.host)
        if settings.host and (parsed.scheme not in ("http", "https") or not parsed.hostname):   # urllib would also open file:// and ftp://; empty = unset, as before
            raise ModelError("the Ollama host must be an http(s) URL with a host name")
        return OllamaProvider(host=settings.host.rstrip("/"), model=settings.model, timeout=settings.timeout,
                              contract_version=CONTRACT_VERSION)
    raise UnknownProvider(f"unknown model provider {str(settings.provider)[:40]!r}; supported: {', '.join(PROVIDERS)}")


def model_options(purpose: str) -> dict[str, Any]:
    """A fresh copy of the provider options of a named purpose, for ``complete(options=...)``. Unknown purpose: ValueError."""
    if purpose not in _OPTIONS:
        raise ValueError("unknown model options purpose")
    return dict(_OPTIONS[purpose])


def load_prompt(name: str, version: int = 1) -> str:
    """Text of ``prompts/<name>.v<version>.txt`` as stored (universal newlines: a CRLF checkout reads the same)."""
    if not re.fullmatch(r"[a-z][a-z0-9_]*", name) or not isinstance(version, int) or version < 1:
        raise ValueError("invalid prompt name or version")
    return (_PROMPTS / f"{name}.v{version}.txt").read_text(encoding="utf-8")
