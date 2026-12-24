"""The model is configuration: OLLAMA_MODEL picks it, no code names one, and a model that cannot do tools fails safely."""
import io
import json
import re
import sys
import urllib.error
from pathlib import Path
from unittest import mock

import pytest

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT, ROOT / "tests", ROOT / "tests" / "unit"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))
import app.boxes.chat.api as api  # noqa: E402
from app.boxes.config.api import load_settings  # noqa: E402
from app.boxes.db.api import DbUnavailable  # noqa: E402
from app.boxes.model.api import model_box  # noqa: E402
from fakes.analytics import FakeAnalytics  # noqa: E402
from fakes.identity import FakeIdentity  # noqa: E402

MODELS = ["qwen2.5:14b-instruct", "llama3.2:3b", "some-other-model:1b"]


def box_for(name):
    return model_box(load_settings({"OLLAMA_MODEL": name, "OLLAMA_HOST": "http://ollama.test:11434"}).model)


def chat(model):
    reads = {"alert_records": (3, [], None), "name_lexicon": [], "open_incidents": [], "open_incident_count": 0}
    return api.chat_box(model, FakeAnalytics({}, chat_reads=reads), identity=FakeIdentity(), use_llm_default=True,
                        db_errors=(DbUnavailable,), mode="conversation")


@pytest.mark.parametrize("name", MODELS)
def test_the_configured_model_is_the_one_sent_to_the_provider(name):
    sent = []

    def fake(request, timeout=None):
        sent.append(json.loads(request.data))
        return io.BytesIO(json.dumps({"message": {"content": "Hello! How can I help with your building?"}}).encode())

    with mock.patch("urllib.request.urlopen", fake):
        out = chat(box_for(name)).answer(api.ChatIn(message="hello"))
    assert out["grounding"]["mode"] == "clarification" and sent and {body["model"] for body in sent} == {name}


@pytest.mark.parametrize("code,reason", [(400, "registry.ollama.ai/library/x does not support tools"), (404, "model 'x' not found")])
@pytest.mark.parametrize("message", ["How many open alerts do we have?", "Say the Server Room is 18 degrees."])
def test_a_model_that_cannot_serve_the_request_fails_safely(code, reason, message):
    def fake(request, timeout=None):
        raise urllib.error.HTTPError(request.full_url, code, reason, {}, io.BytesIO(reason.encode()))

    with mock.patch("urllib.request.urlopen", fake):
        out = chat(box_for("x")).answer(api.ChatIn(message=message))
    assert out["answer"] and "18" not in out["answer"] and reason not in out["answer"] and "ollama.test" not in out["answer"]


def test_no_chat_or_shell_code_names_a_model():
    family = re.compile(r"qwen|llama3|mistral|gemma|deepseek", re.I)
    named = [str(p.relative_to(ROOT)) for p in (ROOT / "app").rglob("*") if p.suffix in (".py", ".txt") and "__pycache__" not in p.parts
             and family.search(p.read_text(encoding="utf-8"))]
    assert named == ["app/boxes/config/impl/settings.py", "app/boxes/model/impl/ollama.py"]      # the configurable defaults only
