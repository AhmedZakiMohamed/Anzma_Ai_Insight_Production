"""Contract of CHAT_MODE=conversation: the bytes sent to Ollama (real provider, stubbed transport), the HTTP body and the mode switch.
The router chat's own pins stay in test_chat_contract.py and must not change."""
import json
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from app.api import chat_lite  # noqa: E402
from app.boxes.chat import api  # noqa: E402
from app.boxes.chat.impl import context, conversation, tool_outcomes  # noqa: E402
from app.boxes.config.api import ModelSettings, load_settings  # noqa: E402
from app.boxes.db.api import DbUnavailable  # noqa: E402
from app.boxes.model import api as model_api  # noqa: E402
from app.boxes.model.impl import ollama  # noqa: E402
from fakes.analytics import FakeAnalytics  # noqa: E402
from fakes.identity import FakeIdentity  # noqa: E402

ANSWER = "There are 3 open alert records in the database [Q1]."


class Response:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return json.dumps(self.payload).encode()


@pytest.fixture
def sent(monkeypatch):
    requests, script = [], [
        {"message": {"content": "", "tool_calls": [{"function": {"name": "count_alerts", "arguments": {"open_only": True}}}]}},
        {"message": {"content": ANSWER}}]
    monkeypatch.setattr(ollama.urllib.request, "urlopen", lambda request, timeout: requests.append(request) or Response(script[len(requests) - 1]))
    conversation._lexicon_cache.clear()
    return requests


def chat_with_real_provider(mode="conversation"):
    provider = model_api.model_box(ModelSettings(host="http://ollama:11434", model="qwen2.5:14b-instruct", timeout=7))
    analytics = FakeAnalytics(chat_reads={"alert_records": (3, [], None)})
    return api.chat_box(provider, analytics, identity=FakeIdentity(), use_llm_default=True, db_errors=(DbUnavailable,), mode=mode)


def test_the_two_requests_to_ollama_are_byte_exact(sent):
    out = chat_with_real_provider().answer(api.ChatIn(message="How many open alerts are there?"))
    assert out["answer"] == ANSWER and out["grounding"] == {"passed": True, "mode": "verified"}
    first, second = sent
    system = context.system_message()
    user = {"role": "user", "content": "How many open alerts are there?\n\n[" + context.LANGUAGE_LINE["en"] + "]"}
    tools = [{"type": "function", "function": t} for t in tool_outcomes.tools_for(None)]
    assert first.data == json.dumps({"model": "qwen2.5:14b-instruct", "messages": [system, user], "stream": False,
                                      "options": {"temperature": 0, "num_ctx": 8192, "num_predict": 450}, "tools": tools,
                                      "keep_alive": "30m"}).encode()
    body = json.loads(second.data)
    assert body["options"] == {"temperature": 0.2, "num_ctx": 8192, "num_predict": 450} and body["keep_alive"] == "30m"
    assert body["messages"][:2] == [system, user]
    assert body["messages"][2] == {"role": "assistant", "content": "",
                                   "tool_calls": [{"function": {"name": "count_alerts", "arguments": {"open_only": True}}}]}
    tool_message = body["messages"][3]
    assert tool_message["role"] == "tool" and tool_message["tool_name"] == "count_alerts" and "name" not in tool_message
    payload = json.loads(tool_message["content"])
    assert payload["status"] == "ok" and payload["facts"]["count"] == 3 and payload["sources"][0]["ref"] == "Q1"
    assert len(body["tools"]) == 12 and first.full_url == "http://ollama:11434/api/chat" and first.get_method() == "POST"


def test_router_mode_sends_the_original_single_request(sent):
    """CHAT_MODE=router (the default and the rollback) is byte-identical to before: one request, the v2 router prompt, 120 tokens."""
    out = chat_with_real_provider("router").answer(api.ChatIn(message="How many open alerts are there?"))
    assert out["tool_routing"] == "MODEL_TOOL"
    body = json.loads(sent[0].data)
    assert body["options"] == {"temperature": 0, "num_ctx": 4096, "num_predict": 120} and len(body["tools"]) == 6
    assert body["messages"][0]["content"] == model_api.load_prompt("chat_tool_router", 2)


def test_the_http_body_carries_grounding_mode_and_the_router_body_does_not(sent):
    app = FastAPI()
    app.include_router(chat_lite.create_router(chat_with_real_provider()))
    body = TestClient(app).post("/chat", json={"message": "How many open alerts are there?"}).json()
    assert body["grounding"] == {"passed": True, "mode": "verified"} and body["tool_routing"] == "MODEL_CONVERSATION"
    assert body["source"] == "DATABASE" and body["answer"] == ANSWER
    sent.clear()
    router = FastAPI()
    router.include_router(chat_lite.create_router(api.chat_box(None, FakeAnalytics(chat_reads={"alert_records": (3, [], None)}),
                                                               identity=FakeIdentity(), use_llm_default=False, db_errors=(DbUnavailable,))))
    assert TestClient(router).post("/chat", json={"message": "How many open alerts are there?"}).json()["grounding"] == {"passed": True}


def test_history_over_the_wire_is_accepted_bounded_and_validated(sent):
    app = FastAPI()
    app.include_router(chat_lite.create_router(chat_with_real_provider()))
    client = TestClient(app)
    history = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}]
    assert client.post("/chat", json={"message": "How many open alerts are there?", "history": history}).status_code == 200
    assert client.post("/chat", json={"message": "hello there", "history": [{"role": "user", "content": 5}]}).status_code == 422
    assert client.post("/chat", json={"message": "hello there", "history": [{"role": "user", "content": "x"}] * 101}).status_code == 422


def test_chat_settings_and_the_box_agree_on_the_modes():
    assert load_settings({}).chat.mode == "router" and load_settings({"CHAT_MODE": " Conversation "}).chat.mode == "conversation"
    with pytest.raises(Exception):
        load_settings({"CHAT_MODE": "chatty"})
