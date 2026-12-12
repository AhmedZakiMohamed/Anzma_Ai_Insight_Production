"""Ollama implementation of the Model box contract (moved from app/adapters/model_providers/ollama_provider.py in step 10;
the request sent to Ollama is unchanged, see tests/contract/model)."""
import http.client
import json
import logging
import time
import urllib.request
from dataclasses import dataclass, field
from typing import Any

from app.boxes.model.api import ModelReply, ToolCall
from app.boxes.model.errors import ModelMalformed, ModelTimeout, ModelUnavailable, UnknownOption

logger = logging.getLogger("anzma.model")
HEALTH_TIMEOUT_S = 2
# G-78: the only option keys a caller may pass (what chat, alerts and model_options() use today)
ALLOWED_OPTIONS = frozenset({"temperature", "num_ctx", "num_predict", "keep_alive"})


def _transport_error(exc: BaseException):
    if isinstance(exc, TimeoutError) or isinstance(getattr(exc, "reason", None), TimeoutError):
        return ModelTimeout()
    return ModelUnavailable()


@dataclass(frozen=True)
class OllamaProvider:
    host: str = field(default="http://localhost:11434", repr=False)   # OLLAMA_HOST may carry user:pass@ (G-57)
    model: str = "qwen2.5:3b"
    timeout: int = 120
    contract_version: str = field(default="", compare=False, repr=False)

    def complete(self, *, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None,
                 response_format: str | dict[str, Any] | None = None,
                 options: dict[str, Any] | None = None) -> ModelReply:
        options = dict(options or {})
        if not ALLOWED_OPTIONS.issuperset(options):
            raise UnknownOption()
        keep_alive = options.pop("keep_alive", None)   # Ollama wants it at the top level, not inside options
        body: dict[str, Any] = {
            "model": self.model,
            "messages": [self._message_for_ollama(message) for message in messages],
            "stream": False,
            "options": options,
        }
        if tools:
            body["tools"] = [self._tool_for_ollama(tool) for tool in tools]
        if response_format is not None:
            body["format"] = response_format
        if keep_alive is not None:
            body["keep_alive"] = keep_alive

        request = urllib.request.Request(
            f"{self.host}/api/chat", data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read()
        except (OSError, http.client.HTTPException, ValueError) as exc:   # URLError, HTTPError and timeouts are OSError
            raise _transport_error(exc) from exc
        try:
            return self._reply(json.loads(raw))
        except (ValueError, TypeError, AttributeError) as exc:
            raise ModelMalformed() from exc

    @staticmethod
    def _reply(payload: dict[str, Any]) -> ModelReply:
        prompt_tokens = payload.get("prompt_eval_count")
        message = payload.get("message") or {}
        calls = []
        for call in message.get("tool_calls") or []:
            function = call.get("function") or {}
            arguments = function.get("arguments") or {}
            if isinstance(arguments, str):
                arguments = json.loads(arguments or "{}")
            calls.append(ToolCall(name=function.get("name", ""), arguments=arguments))
        return ModelReply(
            content=message.get("content") or "",
            tool_calls=tuple(calls),
            prompt_tokens=prompt_tokens,
        )

    def health(self) -> dict:
        """GET /api/version (never a generation), bounded to 2 s, never raises; the message names no host."""
        started = time.monotonic()
        try:
            with urllib.request.urlopen(f"{self.host}/api/version", timeout=HEALTH_TIMEOUT_S) as response:
                response.read()
            ok, message = True, "provider answered"
        except Exception as exc:
            ok, message = False, type(exc).__name__
            logger.warning("model health probe failed: %s", message)
        return {"box": "model", "status": "ok" if ok else "down", "contract_version": self.contract_version,
                "checks": [{"name": "provider", "ok": ok, "latency_ms": round((time.monotonic() - started) * 1000),
                            "message": message}]}

    @staticmethod
    def _message_for_ollama(message: dict[str, Any]) -> dict[str, Any]:
        result = {key: value for key, value in message.items() if key not in ("tool_calls", "name")}
        if message.get("role") == "tool" and message.get("name"):
            result["tool_name"] = message["name"]
        if message.get("tool_calls"):
            result["tool_calls"] = [
                {"function": {"name": call["name"], "arguments": call.get("arguments") or {}}}
                for call in message["tool_calls"]
            ]
        return result

    @staticmethod
    def _tool_for_ollama(tool: dict[str, Any]) -> dict[str, Any]:
        if "function" in tool:  # Accept legacy Ollama-shaped declarations during migration.
            return tool
        return {"type": "function", "function": tool}
