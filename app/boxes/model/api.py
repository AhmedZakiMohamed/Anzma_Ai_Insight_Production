"""Public contract of the Model box (docs/BLACK_BOX_ARCHITECTURE.md section 2.3). The only module other code may import.

Provider-neutral chat completion: ``complete()`` returns a ``ModelReply`` (the Ok outcome) or raises a typed
``ModelError`` (Unavailable / Timeout / Malformed; ``ModelRefused`` exists but is never emitted). Provider-specific code
(Ollama today) lives in ``impl/``; ``model_box()`` picks it from ``ModelSettings.provider`` (env ``MODEL_PROVIDER``).
Prompts are versioned text files in ``prompts/`` read with ``load_prompt()``.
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

CONTRACT_VERSION = "1.0.0"
PROVIDERS = ("ollama",)
_PROMPTS = Path(__file__).resolve().parent / "prompts"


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


def load_prompt(name: str, version: int = 1) -> str:
    """Text of ``prompts/<name>.v<version>.txt`` as stored (universal newlines: a CRLF checkout reads the same)."""
    if not re.fullmatch(r"[a-z][a-z0-9_]*", name) or not isinstance(version, int) or version < 1:
        raise ValueError("invalid prompt name or version")
    return (_PROMPTS / f"{name}.v{version}.txt").read_text(encoding="utf-8")
