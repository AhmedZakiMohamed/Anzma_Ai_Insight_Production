"""Compatibility facade for the former provider-specific alert explainer.

New application/domain code uses ``app.boxes.alerts.impl.explanation`` and receives a provider through the Model box
(``app.boxes.model.api``). Moved here from ``app/adapters/model_providers`` in step 10: it calls the Alerts explanation
policy, so it is Alerts code (the Model box may not import Alerts). Housekeeping candidate (step 21).
"""
from dataclasses import replace

from app.boxes.config.api import config_box
from app.boxes.model.api import model_box
from app.boxes.alerts.impl.explanation import explain as _explain
from app.boxes.alerts.impl.recommendations import eligible
from app.boxes.alerts.impl.grounding import (
    build_package, check_text, normalize_summary, parse_citations,
)

_MODEL = config_box().model()
OLLAMA_HOST = _MODEL.host
OLLAMA_MODEL = _MODEL.model
OLLAMA_TIMEOUT = _MODEL.timeout


def _provider():
    return model_box(replace(_MODEL, host=OLLAMA_HOST, model=OLLAMA_MODEL, timeout=OLLAMA_TIMEOUT))


def call_ollama(messages):
    """Legacy helper. Prefer injecting the Model box at the application boundary."""
    return _provider().complete(messages=messages, response_format="json", options={"temperature": 0}).content


def explain(alert, asset, use_llm=True):
    """Legacy helper retained for scripts; production paths inject the provider explicitly."""
    return _explain(alert, asset, use_llm=use_llm, provider=_provider() if use_llm else None)
