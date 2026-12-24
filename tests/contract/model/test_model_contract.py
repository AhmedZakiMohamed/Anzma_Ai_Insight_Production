"""Contract of the Model box (api.py): the real implementation with a stubbed transport (urlopen is replaced, no network
call is ever made) and the fake in tests/fakes/model.py."""
import inspect
import json
import logging
import socket
import sys
import urllib.error
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # tests/ (for fakes.model)
from app.boxes.config.api import ModelSettings, config_box  # noqa: E402
from app.boxes.model import api, errors as api_errors  # noqa: E402
from app.boxes.model.impl import ollama as impl  # noqa: E402
from fakes.model import FakeModel  # noqa: E402

SECRET = "hunter2"
SETTINGS = ModelSettings(host=f"http://u:{SECRET}@ollama:11434/", model="qwen2.5:3b", timeout=17)
REPLY = {"message": {"content": "hi", "tool_calls": [{"function": {"name": "rank_offline_devices",
                                                                   "arguments": {"start_date": "2026-11-01"}}}]},
         "prompt_eval_count": 12}
EXPECTED = api.ModelReply(content="hi", tool_calls=(api.ToolCall("rank_offline_devices", {"start_date": "2026-11-01"}),),
                          prompt_tokens=12)


class _Response:
    def __init__(self, raw: bytes):
        self.raw = raw

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return self.raw


class Transport:
    """Stands in for urllib.request.urlopen: records (request, timeout), answers ``raw`` or raises ``fail_with``."""

    def __init__(self):
        self.calls, self.raw, self.fail_with = [], json.dumps(REPLY).encode(), None

    def __call__(self, request, timeout):
        self.calls.append((request, timeout))
        if self.fail_with is not None:
            raise self.fail_with
        return _Response(self.raw)


@pytest.fixture
def transport(monkeypatch):
    t = Transport()
    monkeypatch.setattr(impl.urllib.request, "urlopen", t)
    return t


def _real(transport):
    return api.model_box(SETTINGS)


def _fake(error=None):
    return FakeModel(reply=EXPECTED, fail_with=error)


@pytest.fixture(params=["real", "fake"])
def model(request, transport):
    return _real(transport) if request.param == "real" else _fake()


@pytest.fixture(params=[(urllib.error.URLError(ConnectionRefusedError(f"password={SECRET}")), api.ModelUnavailable),
                        (ConnectionResetError(), api.ModelUnavailable),
                        (urllib.error.HTTPError("http://x", 500, "boom", {}, None), api.ModelUnavailable),
                        (socket.timeout("timed out"), api.ModelTimeout),
                        (urllib.error.URLError(TimeoutError()), api.ModelTimeout)],
                ids=["refused", "reset", "http500", "timeout", "connect-timeout"])
def failure(request):
    return request.param


def test_contract_version_and_protocol_shape():
    assert api.CONTRACT_VERSION == "1.3.0"   # 1.3.0: conversation profiles; 1.2.0: option allowlist (G-78)
    params = inspect.signature(api.ModelAPI.complete).parameters
    assert list(params) == ["self", "messages", "tools", "response_format", "options"]
    assert all(params[p].kind is inspect.Parameter.KEYWORD_ONLY for p in list(params)[1:])
    assert list(inspect.signature(api.ModelAPI.health).parameters) == ["self"]
    assert [f for f in api.ModelReply.__dataclass_fields__] == ["content", "tool_calls", "prompt_tokens"]


def test_complete_returns_a_reply_with_tool_calls(model):
    assert model.complete(messages=[{"role": "user", "content": "q"}], tools=[{"name": "rank_offline_devices"}]) == EXPECTED


@pytest.mark.parametrize("kind", ["real", "fake"])
def test_transport_failures_are_typed_and_carry_no_provider_text(kind, failure, transport, caplog):
    exc, typed = failure
    transport.fail_with = exc
    box = _real(transport) if kind == "real" else _fake(typed())
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(typed) as err:
            box.complete(messages=[{"role": "user", "content": "q"}])
    assert isinstance(err.value, api.ModelError) and err.value.retryable is True
    assert err.value.code in ("MODEL_UNAVAILABLE", "MODEL_TIMEOUT")
    assert SECRET not in str(err.value) and "ollama" not in str(err.value) and SECRET not in caplog.text


@pytest.mark.parametrize("kind", ["real", "fake"])
@pytest.mark.parametrize("raw", [b"not json", b"[1, 2]",
                                 json.dumps({"message": {"tool_calls": [{"function": {"name": "x",
                                                                                      "arguments": "{bad"}}]}}).encode()],
                         ids=["not-json", "not-an-object", "bad-tool-arguments"])
def test_unreadable_reply_is_malformed(kind, raw, transport):
    transport.raw = raw
    box = _real(transport) if kind == "real" else _fake(api.ModelMalformed())
    with pytest.raises(api.ModelMalformed) as err:
        box.complete(messages=[{"role": "user", "content": "q"}])
    assert (err.value.code, err.value.retryable) == ("MODEL_MALFORMED", False)


def test_refused_exists_but_is_never_emitted():
    assert issubclass(api.ModelRefused, api.ModelError) and api.ModelRefused.code == "MODEL_REFUSED"
    app_dir = Path(__file__).resolve().parents[3] / "app"
    raisers = [p for p in app_dir.rglob("*.py") if "ModelRefused(" in p.read_text(encoding="utf-8")
               and p.name != "errors.py"]
    assert raisers == []


def test_health_is_plain_data(model):
    h = model.health()
    assert isinstance(h, dict) and (h["box"], h["status"], h["contract_version"]) == ("model", "ok", "1.3.0")
    assert h["checks"][0]["ok"] is True


@pytest.mark.parametrize("kind", ["real", "fake"])
def test_health_down_never_raises_and_names_no_host(kind, transport):
    transport.fail_with = urllib.error.URLError(f"password={SECRET}")
    h = (_real(transport) if kind == "real" else FakeModel(down=True)).health()
    assert h["status"] == "down" and h["checks"][0]["ok"] is False
    assert SECRET not in repr(h) and "ollama:11434" not in repr(h)


# ---- real implementation only: what is sent to Ollama (identical to the code it replaced) ----
def test_real_health_is_a_cheap_bounded_probe_not_a_generation(transport):
    api.model_box(SETTINGS).health()
    (request, timeout), = transport.calls
    assert request == f"http://u:{SECRET}@ollama:11434/api/version" and timeout == 2


def test_real_chat_router_request_is_byte_identical(transport):
    """chat_lite's tool-router call: keep_alive now travels in options; the request body must not change."""
    messages = [{"role": "system", "content": "S"}, {"role": "user", "content": "U"}]
    tools = [{"name": "t", "parameters": {"type": "object"}}]
    options = {"temperature": 0, "num_ctx": 4096, "num_predict": 120, "keep_alive": "30m"}
    api.model_box(SETTINGS).complete(messages=messages, tools=tools, options=options)
    (request, timeout), = transport.calls
    old_body = {"model": "qwen2.5:3b", "messages": messages, "stream": False,
                "options": {"temperature": 0, "num_ctx": 4096, "num_predict": 120},
                "tools": [{"type": "function", "function": tools[0]}], "keep_alive": "30m"}
    assert request.data == json.dumps(old_body).encode("utf-8")
    assert request.full_url == f"http://u:{SECRET}@ollama:11434/api/chat" and timeout == 17
    assert request.get_method() == "POST" and request.headers == {"Content-type": "application/json"}
    assert "keep_alive" in options   # the caller's dict is not changed


def test_unknown_option_key_is_refused_before_any_request(transport):
    """G-78: only temperature, num_ctx, num_predict, keep_alive pass; the refusal is fixed text and sends nothing."""
    with pytest.raises(api_errors.UnknownOption) as err:
        api.model_box(SETTINGS).complete(messages=[], options={"temperature": 0, "stop": ["x"], "SECRET_KEY": 1})
    assert err.value.message == "model option not allowed" and "SECRET_KEY" not in str(err.value)
    assert isinstance(err.value, api_errors.ModelError) and not transport.calls


def test_chat_tool_router_profile_sends_the_same_bytes_as_the_old_inline_options(transport):
    """G-56: chat now asks for model_options("chat_tool_router") instead of carrying the dict; the body sent to Ollama is the
    same bytes as with the old inline dict (literal below, as chat_lite had it at c6b4f9b)."""
    old_inline = {"temperature": 0, "num_ctx": 4096, "num_predict": 120, "keep_alive": "30m"}
    profile = api.model_options("chat_tool_router")
    assert list(profile.items()) == list(old_inline.items())          # same keys, values and order
    messages = [{"role": "system", "content": "S"}, {"role": "user", "content": "U"}]
    tools = [{"name": "t", "parameters": {"type": "object"}}]
    box = api.model_box(SETTINGS)
    box.complete(messages=messages, tools=tools, options=old_inline)
    box.complete(messages=messages, tools=tools, options=profile)
    (old_request, _), (new_request, _) = transport.calls
    assert new_request.data == old_request.data
    profile["num_ctx"] = 1
    assert api.model_options("chat_tool_router")["num_ctx"] == 4096   # a fresh copy each time
    with pytest.raises(ValueError):
        api.model_options("nope")


def test_real_explanation_request_is_byte_identical(transport):
    """explanation.py's call: JSON format, temperature 0, no tools, no keep_alive."""
    messages = [{"role": "system", "content": "S"}, {"role": "user", "content": "U"}]
    api.model_box(SETTINGS).complete(messages=messages, response_format="json", options={"temperature": 0})
    (request, _), = transport.calls
    old_body = {"model": "qwen2.5:3b", "messages": messages, "stream": False, "options": {"temperature": 0},
                "format": "json"}
    assert request.data == json.dumps(old_body).encode("utf-8")


def test_factory_reads_model_settings_through_the_config_box():
    s = config_box({}).model()
    assert s.provider == "ollama"
    box = api.model_box(config_box({"OLLAMA_HOST": "http://m:1/", "OLLAMA_TIMEOUT": "9"}).model())
    assert (box.host, box.model, box.timeout) == ("http://m:1", "qwen2.5:3b", 9)
    assert api.model_box(config_box({"MODEL_PROVIDER": " Ollama "}).model()).host == "http://localhost:11434"


def test_unknown_provider_fails_closed():
    with pytest.raises(api.UnknownProvider) as err:
        api.model_box(config_box({"MODEL_PROVIDER": "openai"}).model())
    assert err.value.code == "MODEL_UNKNOWN_PROVIDER" and "openai" in err.value.message


def test_load_prompt_rejects_paths():
    for bad in ("../api", "x/y", "", "A"):
        with pytest.raises(ValueError):
            api.load_prompt(bad)
    with pytest.raises(ValueError):
        api.load_prompt("chat_tool_router", 0)


def test_provider_repr_hides_host_credentials():
    from app.boxes.model.impl.ollama import OllamaProvider
    assert "secret" not in repr(OllamaProvider(host="http://user:secret@ollama:11434"))


@pytest.mark.parametrize("host", ["file:///etc/passwd", "ftp://example.org", "ollama:11434", "http://"])
def test_non_http_host_is_refused_at_build_time(host):
    s = config_box().model()
    with pytest.raises(api.ModelError):
        api.model_box(ModelSettings(**{**s.__dict__, "host": host}))
