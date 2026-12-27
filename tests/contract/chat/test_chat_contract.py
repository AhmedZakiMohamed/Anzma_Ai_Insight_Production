"""Contract of the Chat box (api.py): the real implementation over the Model and Analytics fakes of tests/fakes (no database, no
network) and the fake in tests/fakes/chat.py. Pins what the HTTP edge and the shell rely on: typed errors, plain-data health,
tool routing through the Analytics API only (no cursor, no SQL in chat), the deterministic model-down fallback, and the bytes
of the tool-router request to Ollama (G-56). The answer texts themselves are covered by the unit tests moved with the code and
by the chat characterisation goldens (unchanged)."""
import ast
import inspect
import json
import sys
from pathlib import Path
from unittest import mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # tests/ (for fakes.*)
from app.api import chat_lite  # noqa: E402  (the HTTP edge of this box, for the wire test)
from app.boxes.chat import api  # noqa: E402
from app.boxes.chat.impl import tool_router  # noqa: E402
from app.boxes.config.api import ModelSettings  # noqa: E402
from app.boxes.db.api import DbUnavailable  # noqa: E402
from app.boxes.model import api as model_api  # noqa: E402
from app.boxes.model.api import ModelReply, ModelUnavailable, ToolCall  # noqa: E402
from app.boxes.model.impl import ollama  # noqa: E402
from app.boxes.identity.impl.rbac import Authorization, Scope  # noqa: E402
from fakes.analytics import FakeAnalytics  # noqa: E402
from fakes.chat import FakeChat  # noqa: E402
from fakes.identity import FakeIdentity  # noqa: E402
from fakes.model import FakeModel  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
SECRET = "hunter2"
DOORS = "Which doors opened after 8 PM from 2026-11-01 through 2026-11-07?"
DOORS_ONLY = Authorization(1, "u@x", frozenset({"chat.use", "analytics.run"}), (Scope(7, "ACCESS_CONTROL"),))
DOOR_RESULT = {"tool": "doors.after_hours", "status": "COMPLETE", "complete": True, "total_rows": 1, "truncated": False,
               "limitations": [], "data_as_of": None, "limitation_codes": [], "limitation_details": [],
               "rows": [{"building_code": "HQ", "asset_code": "D-1", "door": "North Door",
                         "evidence_refs": [{"event_id": 7, "source_event_id": "evt-7", "source_code": "reference"}]}]}
# what chat_lite sent at c6b4f9b (options, tools; the prompt is the versioned v1 file) - the request bytes must not change
OLD_OPTIONS = {"temperature": 0, "num_ctx": 4096, "num_predict": 120, "keep_alive": "30m"}
_DATES = {"start_date": {"type": "string", "description": "Inclusive ISO date YYYY-MM-DD"},
          "end_date": {"type": "string", "description": "Inclusive ISO date YYYY-MM-DD"},
          "building_code": {"type": "string"}}
OLD_TOOLS = [
    {"name": "analyze_after_hours_doors",
     "description": "Count explicit physical door-open events after the user-stated local time, or 20:00 by default.",
     "parameters": {"type": "object", "properties": _DATES, "required": ["start_date", "end_date"]}},
    {"name": "rank_offline_devices", "description": "Rank devices by explicit offline incidents in a date range.",
     "parameters": {"type": "object", "properties": _DATES, "required": ["start_date", "end_date"]}},
]


EXPECTED_TOOL_NAMES = ["analyze_after_hours_doors", "rank_offline_devices", "count_alerts", "list_open_incidents",
                       "list_offline_cameras", "get_latest_reading"]


def real(model=None, analytics=None, use_llm_default=False):
    return api.chat_box(model, analytics if analytics is not None else FakeAnalytics(DOOR_RESULT),
                        identity=FakeIdentity(), use_llm_default=use_llm_default, db_errors=(DbUnavailable,))


def ask(message, **body):
    return api.ChatIn(message=message, **body)


@pytest.fixture(params=["real", "fake"])
def box(request):
    return real() if request.param == "real" else FakeChat()


# ---- the contract itself ----
def test_contract_version_and_protocol_shape():
    assert api.CONTRACT_VERSION == "2.1.0"
    shape = {n: list(inspect.signature(getattr(api.ChatAPI, n)).parameters)
             for n in ("suggested_questions", "answer", "health")}
    assert shape == {"suggested_questions": ["self", "authorization"],
                     "answer": ["self", "body", "authorization", "scoped_systems"], "health": ["self"]}
    assert issubclass(api.ChatInvalid, api.ChatError) and api.ChatScopeRequired.code == "AUTH_SCOPE_REQUIRED"
    assert api.ChatUnavailable.retryable is True


def test_health_is_plain_data_and_never_raises(box):
    h = box.health()
    assert isinstance(h, dict) and (h["box"], h["status"], h["contract_version"]) == ("chat", "ok", "2.1.0")
    assert set(h["checks"][0]) == {"name", "ok", "latency_ms", "message"}


def test_blank_message_is_chat_invalid(box):
    with pytest.raises(api.ChatInvalid) as err:
        box.answer(ask("   "))
    assert err.value.message == "message is required"


def test_suggested_questions_shape(box):
    out = box.suggested_questions()
    assert set(out) == {"questions", "extra", "intents"} and out["questions"]


# ---- real implementation: routing, scope, fallbacks ----
def test_restricted_suggestions_only_offer_what_the_scope_answers():
    assert real().suggested_questions(DOORS_ONLY)["questions"] == [
        "Which doors opened after hours from 2026-11-01 to 2026-11-07?"]


def test_typed_tool_goes_through_the_analytics_api_without_a_cursor():   # G-70
    analytics = FakeAnalytics(DOOR_RESULT)
    analytics.execute = mock.Mock(wraps=analytics.execute)
    out = real(analytics=analytics).answer(ask(DOORS, use_llm=False))
    assert out["source"] == "DETERMINISTIC_ANALYTICS" and out["tool_routing"] == "DETERMINISTIC_FALLBACK"
    (call,) = analytics.execute.call_args_list
    assert call.args[0] == "doors.after_hours" and "cursor" not in call.kwargs
    assert not [c for c in analytics.calls if c[0] == "chat_reads"]


def test_fallback_queries_go_through_chat_reads():
    analytics = FakeAnalytics(chat_reads={"alert_records": (3, [], None)})
    out = real(analytics=analytics).answer(ask("How many open alerts are there?"))
    assert out["answer"].startswith("There are 3 open alert records in the database (all time).")
    assert ("chat_reads.alert_records", (), {"severity": None, "statuses": ["open", "acknowledged"], "hours": None}) in analytics.calls


def test_restricted_user_with_an_unscoped_question_gets_scope_required():
    with pytest.raises(api.ChatScopeRequired) as err:
        real().answer(ask("How many open alerts are there?", building_code="B7"), authorization=DOORS_ONLY,
                      scoped_systems=["ACCESS_CONTROL"])
    assert err.value.message == "This question is not supported by a safely scoped chat analysis."


def test_restricted_user_never_calls_the_model():
    model = FakeModel()
    real(model=model, use_llm_default=True).answer(ask(DOORS, building_code="B7"), authorization=DOORS_ONLY)
    assert model.calls == []


@pytest.mark.parametrize("error", [ModelUnavailable(), RuntimeError(f"provider bug {SECRET}")])
def test_model_failure_falls_back_deterministically_and_says_so(error, caplog):   # G-79: typed and untyped alike
    analytics = FakeAnalytics(DOOR_RESULT)
    out = real(model=FakeModel(fail_with=error), analytics=analytics).answer(ask(DOORS, use_llm=True))
    assert out["tool_routing"] == "DETERMINISTIC_FALLBACK" and "language model was unavailable" in out["answer"]
    assert [c[0] for c in analytics.calls] == ["execute"]                 # the analysis runs once
    assert SECRET not in caplog.text and type(error).__name__ in caplog.text


def test_injected_tool_call_cannot_reach_an_unapproved_tool():
    model = FakeModel(reply=ModelReply(tool_calls=(ToolCall("execute_sql", {"sql": "DROP TABLE alerts"}),)))
    analytics = FakeAnalytics(DOOR_RESULT)
    out = real(model=model, analytics=analytics).answer(ask(DOORS, use_llm=True))
    assert out["tool_routing"] == "DETERMINISTIC_FALLBACK"
    assert [c[0] for c in analytics.calls] == ["execute"] and analytics.calls[0][1][0] == "doors.after_hours"


def test_model_gets_the_named_options_profile_and_the_versioned_prompt():   # G-56
    model = FakeModel()
    real(model=model).answer(ask(DOORS, use_llm=True))
    (call,) = model.calls
    assert list(call["options"].items()) == list(OLD_OPTIONS.items())
    # Step 2: the router now offers the six registered operational tools (the first two are unchanged) and prompt v2
    assert call["tools"] == tool_router.model_tools()
    assert [t["name"] for t in call["tools"][:2]] == [t["name"] for t in OLD_TOOLS]
    assert [t["name"] for t in call["tools"]] == EXPECTED_TOOL_NAMES
    assert call["messages"][0]["content"] == model_api.load_prompt("chat_tool_router", 2)


def test_tool_router_request_to_ollama_is_byte_identical(monkeypatch):   # G-56: the real provider, transport stubbed
    sent = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return json.dumps({"message": {"content": "", "tool_calls": [{"function": {
                "name": "analyze_after_hours_doors",
                "arguments": {"start_date": "2026-11-01", "end_date": "2026-11-07"}}}]}}).encode()

    monkeypatch.setattr(ollama.urllib.request, "urlopen", lambda request, timeout: sent.append(request) or Response())
    provider = model_api.model_box(ModelSettings(host="http://ollama:11434", model="qwen2.5:3b", timeout=7))
    out = real(model=provider).answer(ask(DOORS, use_llm=True))
    assert out["tool_routing"] == "MODEL_TOOL"
    old_body = {"model": "qwen2.5:3b",
                "messages": [{"role": "system", "content": model_api.load_prompt("chat_tool_router", 2)},
                             {"role": "user", "content": DOORS}],
                "stream": False, "options": {"temperature": 0, "num_ctx": 4096, "num_predict": 120},
                "tools": [{"type": "function", "function": t} for t in tool_router.model_tools()], "keep_alive": "30m"}
    (request,) = sent
    assert request.data == json.dumps(old_body).encode("utf-8")


def test_database_failure_is_chat_unavailable_without_driver_text():
    analytics = FakeAnalytics(fail_with=DbUnavailable(f"password={SECRET}"))
    with pytest.raises(api.ChatUnavailable) as err:
        real(analytics=analytics).answer(ask("How many open alerts are there?"))
    assert err.value.message == "Database unavailable" and SECRET not in str(err.value)


def test_chat_box_runs_no_sql_and_imports_no_db_box():
    for path in sorted((ROOT / "app/boxes/chat").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        strings = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
        assert not [s for s in strings if any(k in s for k in ("SELECT ", "INSERT ", "UPDATE ", "DELETE ", " JOIN "))], path
        mods = [f"{n.module}.{x.name}" if n.module == "app.boxes.db" else n.module
                for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for x in n.names]
        allowed = {"app.boxes.db.api"} if path.name == "answers.py" else set()   # the one allowlisted lookup: authorized building codes
        assert not [m for m in mods if m and ((m.startswith("app.boxes.db") and m not in allowed) or "psycopg" in m)], path


# ---- the HTTP edge over the real box: same status codes and bodies as the old route ----
def _client(chat, authz=None):
    app = FastAPI()

    @app.middleware("http")
    async def set_authz(request, call_next):
        if authz is not None:
            request.state.authorization = authz
        return await call_next(request)

    app.include_router(chat_lite.create_router(chat))
    return TestClient(app)


def test_wire_status_codes_and_bodies():
    client = _client(real())
    r = client.post("/chat", json={"message": "   "})
    assert (r.status_code, r.json()) == (400, {"detail": "message is required"})
    assert client.post("/chat", json={"message": "x"}).status_code == 422            # ChatIn validation unchanged
    r = _client(real(), DOORS_ONLY).post("/chat", json={"message": "How many alerts?", "building_code": "B7"})
    assert (r.status_code, r.json()) == (403, {"detail": {
        "code": "AUTH_SCOPE_REQUIRED", "message": "This question is not supported by a safely scoped chat analysis."}})
    down = real(analytics=FakeAnalytics(fail_with=DbUnavailable(f"password={SECRET}")))
    r = _client(down).post("/chat", json={"message": "How many alerts?"})
    assert (r.status_code, r.json()) == (503, {"detail": "Database unavailable"})
    r = _client(FakeChat()).get("/chat/questions")
    assert r.status_code == 200 and r.json()["intents"] == ["grounded_db_questions"]


def test_shell_builds_the_chat_box_and_reports_its_health():
    from app.shell import container as shell
    from fakes.config import FakeConfig
    from fakes.db import FakeDb
    c = shell.build_container(overrides={"config": FakeConfig(), "db": FakeDb(), "model": FakeModel(),
                                         "analytics": FakeAnalytics()})
    assert c.chat.health()["box"] == "chat" and c.health()["chat"].status == "ok"
    assert shell.build_container(overrides={"config": FakeConfig(), "db": FakeDb(), "model": FakeModel(),
                                            "chat": FakeChat(down=True)}).health()["chat"].status == "down"
