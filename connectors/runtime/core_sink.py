"""The runtime's only route to Core: the authenticated, versioned ingestion API (``POST /api/v1/ingest/batches``, contract 1.0).

Core is reached over HTTP with a bearer key and nothing else: no import of ``app``, no shared database, no shared process.
The batch is submitted exactly as the adapter built it (the contract is not altered here); a batch that does not claim contract
1.0 is refused before it leaves. The key is held privately and never appears in a repr, log or error.
"""
from __future__ import annotations

import http.client
import json
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Iterable, Mapping, Protocol
from urllib.parse import urlsplit

from connectors.engine.acceptance import unlinked_refusal
from connectors.engine.batch import CONTRACT_VERSION
from connectors.engine.retry import is_retryable_http_status, retry_delay_seconds
from connectors.sdk import ConnectorFailure, ErrorCategory, classify_http_status

INGEST_PATH = "/api/v1/ingest/batches"
MAX_RESPONSE_BYTES = 1_000_000
MAX_BATCH_BYTES = 8 * 1024 * 1024
LOOPBACK = {"localhost", "127.0.0.1", "::1"}


class CoreSink(Protocol):
    def submit(self, batch: Mapping[str, Any]) -> Mapping[str, Any]: ...


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None   # the bearer key must never follow a redirect


def _http_category(status: int) -> ErrorCategory:
    if status in (401, 403, 429):
        return classify_http_status(status)
    if 500 <= status <= 599:
        return ErrorCategory.CONNECTION
    return ErrorCategory.CORE_REJECTED


DEFAULT_RETRIES = 2      # extra attempts after the first (waits 1 s, then 2 s; a usable Retry-After is honoured, capped)


class HttpCoreSink:
    """Submits one batch per call. A transient failure (429, 5xx, connection error or timeout) is retried a bounded number of times with
    the SAME body and therefore the same ``batch_id``: Core treats a repeat as an idempotent replay, so a retry can never duplicate rows.
    Plain HTTP is allowed only for loopback and for the hosts in ``allow_http_hosts`` (an explicit, internal-network opt-in)."""

    def __init__(self, base_url: str, api_key: str, *, timeout: float = 15.0, retries: int = DEFAULT_RETRIES,
                 allow_http_hosts: Iterable[str] = (), sleep: Callable[[float], None] = time.sleep):
        parts = urlsplit(base_url)
        if (parts.scheme not in {"http", "https"} or not parts.hostname or parts.username or parts.password
                or parts.query or parts.fragment or parts.path not in {"", "/"}):
            raise ValueError("Core URL must be scheme://host[:port] without path, credentials, query or fragment")
        allowed = LOOPBACK | {h.strip().lower() for h in allow_http_hosts if h and h.strip()}
        if parts.scheme != "https" and parts.hostname.lower() not in allowed:
            raise ValueError("Core URL must use HTTPS outside loopback development (or an explicitly allowed internal host)")
        if isinstance(retries, bool) or not isinstance(retries, int) or not 0 <= retries <= 5:
            raise ValueError("retries must be an integer from 0 to 5")
        if not isinstance(api_key, str) or not api_key.strip() or not api_key.isascii():
            raise ValueError("a Core API key is required")
        self._url, self._key, self._timeout = base_url.rstrip("/") + INGEST_PATH, api_key, timeout
        self._retries, self._sleep = retries, sleep
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())

    def __repr__(self) -> str:
        return "HttpCoreSink(...)"

    def submit(self, batch: Mapping[str, Any]) -> Mapping[str, Any]:
        if not isinstance(batch, Mapping) or batch.get("contract_version") != CONTRACT_VERSION:
            raise ConnectorFailure(ErrorCategory.CORE_REJECTED, f"only ingestion contract {CONTRACT_VERSION} batches are sent")
        body = json.dumps(batch, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        if len(body) > MAX_BATCH_BYTES:
            raise ConnectorFailure(ErrorCategory.CORE_REJECTED, "batch exceeds the size limit")
        request = urllib.request.Request(self._url, data=body, method="POST", headers={
            "Authorization": "Bearer " + self._key, "Content-Type": "application/json; charset=utf-8"})
        raw = b""
        for attempt in range(self._retries + 1):
            try:
                with self._opener.open(request, timeout=self._timeout) as response:
                    raw = response.read(MAX_RESPONSE_BYTES + 1)
                break
            except urllib.error.HTTPError as exc:
                if is_retryable_http_status(exc.code) and attempt < self._retries:
                    self._sleep(retry_delay_seconds(attempt, exc.headers))
                    continue
                kept = unlinked_refusal(exc)
                if kept is not None:          # not a failure: the delivery gate (require_full_acceptance) judges it
                    return kept
                raise ConnectorFailure(_http_category(exc.code), f"Core ingestion returned HTTP {exc.code}", sensitive=(self._key,)) from None
            except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException):
                if attempt < self._retries:
                    self._sleep(retry_delay_seconds(attempt))
                    continue
                raise ConnectorFailure(ErrorCategory.CONNECTION, "Core ingestion request failed", sensitive=(self._key,)) from None
        if len(raw) > MAX_RESPONSE_BYTES:
            raise ConnectorFailure(ErrorCategory.PROTOCOL, "Core response too large")
        try:
            result = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ConnectorFailure(ErrorCategory.PROTOCOL, "Core returned invalid JSON") from None
        if not isinstance(result, dict):
            raise ConnectorFailure(ErrorCategory.PROTOCOL, "Core returned an invalid ingestion response")
        return result
