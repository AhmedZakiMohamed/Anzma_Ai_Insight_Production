"""Compatibility facade for the former provider-specific alert explainer.

New application/domain code uses ``app.domain.ai.explanation`` and receives a
provider through the ``ModelProvider`` contract. Ollama's HTTP implementation
lives in ``ollama_provider.py``.
"""
from app.adapters.model_providers.ollama_provider import OllamaProvider
from app.boxes.config.api import load_model_settings
from app.domain.ai.explanation import explain as _explain
from app.domain.ai.recommendations import eligible
from app.domain.evidence.grounding import (
    build_package, check_text, normalize_summary, parse_citations,
)

_MODEL = load_model_settings()
OLLAMA_HOST = _MODEL.host
OLLAMA_MODEL = _MODEL.model
OLLAMA_TIMEOUT = _MODEL.timeout


def _provider():
    return OllamaProvider(host=OLLAMA_HOST.rstrip("/"), model=OLLAMA_MODEL, timeout=OLLAMA_TIMEOUT)


def call_ollama(messages):
    """Legacy helper. Prefer injecting ``OllamaProvider`` at the application boundary."""
    return _provider().complete(messages=messages, response_format="json", options={"temperature": 0}).content


def explain(alert, asset, use_llm=True):
    """Legacy helper retained for scripts; production paths inject the provider explicitly."""
    return _explain(alert, asset, use_llm=use_llm, provider=_provider() if use_llm else None)
