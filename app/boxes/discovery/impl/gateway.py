"""HttpConnectorGateway (private): the one call from Core to the connector runtime, ``POST /v1/instances/{id}/discover``
(docs/RUNTIME_DEPLOYMENT.md section 8). URL and token file come from Config only; nothing from a reply is echoed in an error."""
from __future__ import annotations

import json
import re
import ssl
import time

import httpx

from app.boxes.discovery.errors import GatewayError

MAX_REPLY_BYTES = 32 * 1024 * 1024     # equal to the runtime's cap (owner decision O2); a constant, not a setting
_ERROR_BODY_BYTES = 64 * 1024
_INSTANCE_RE = re.compile(r"[a-z0-9][a-z0-9_.-]{0,63}")
_BY_CODE = {(404, None): "NOT_FOUND", (413, "DISCOVERY_TOO_LARGE"): "TOO_LARGE", (422, "CAPABILITY_MISSING"): "UNSUPPORTED",
            (502, "SOURCE_AUTH_FAILED"): "SOURCE_AUTH_FAILED", (503, "DISCOVERY_DISABLED"): "DISABLED",
            (504, "DISCOVERY_TIMEOUT"): "TIMEOUT", (502, "SOURCE_ERROR"): "SOURCE_ERROR"}


def _reject_constant(_name):
    raise ValueError("non-finite number")


def _retry_after(headers) -> int | None:
    try:
        return min(max(int(headers.get("Retry-After", "")), 0), 900)
    except ValueError:
        return None


def _is_tls(exc: BaseException) -> bool:
    while exc is not None:
        if isinstance(exc, ssl.SSLError):
            return True
        exc = exc.__cause__ or exc.__context__
    return False


class HttpConnectorGateway:
    def __init__(self, settings, *, transport: httpx.BaseTransport | None = None):
        self._url, self._token_file, self._timeout, self._transport = settings.runtime_url, settings.token_file, settings.timeout_seconds, transport

    def _token(self) -> str:
        try:
            with open(self._token_file, "rb") as f:
                raw = f.read(257).strip()
            token = raw.decode("ascii")
        except (OSError, ValueError):
            raise GatewayError("NOT_CONFIGURED") from None
        if not 32 <= len(token) <= 256:
            raise GatewayError("NOT_CONFIGURED")
        return token

    def discover(self, instance_id: str) -> dict:
        if not _INSTANCE_RE.fullmatch(instance_id or ""):
            raise GatewayError("NOT_CONFIGURED")
        token = self._token()   # read at every call, never kept
        deadline = time.monotonic() + self._timeout
        try:
            with httpx.Client(follow_redirects=False, trust_env=False, transport=self._transport,
                              timeout=httpx.Timeout(self._timeout, connect=5)) as client:
                with client.stream("POST", f"{self._url}/v1/instances/{instance_id}/discover",
                                   headers={"Authorization": f"Bearer {token}"}) as response:
                    return self._answer(response, deadline)
        except GatewayError:
            raise
        except httpx.HTTPError as exc:
            raise GatewayError("TLS_FAILED" if _is_tls(exc) else "UNREACHABLE") from None

    def _answer(self, response: httpx.Response, deadline: float) -> dict:
        status = response.status_code
        if status != 200:
            raise self._error(status, self._body(response, _ERROR_BODY_BYTES, deadline, truncate=True), response.headers)
        if not response.headers.get("content-type", "").lower().startswith("application/json"):
            raise GatewayError("BAD_RESPONSE")
        length = response.headers.get("content-length", "")
        if not length.isdigit():
            raise GatewayError("BAD_RESPONSE")
        if int(length) > MAX_REPLY_BYTES:
            raise GatewayError("TOO_LARGE")
        data = self._parse(self._body(response, MAX_REPLY_BYTES, deadline))
        snapshot = data.get("snapshot") if isinstance(data, dict) else None
        if not isinstance(snapshot, dict):
            raise GatewayError("BAD_RESPONSE")
        return snapshot

    @staticmethod
    def _body(response: httpx.Response, cap: int, deadline: float, *, truncate: bool = False) -> bytes:
        raw = bytearray()
        for chunk in response.iter_bytes():
            raw.extend(chunk)
            if len(raw) > cap:
                if truncate:
                    return b""
                raise GatewayError("TOO_LARGE")
            if time.monotonic() > deadline:
                raise GatewayError("UNREACHABLE")
        return bytes(raw)

    @staticmethod
    def _parse(raw: bytes):
        try:
            return json.loads(raw, parse_constant=_reject_constant)
        except (ValueError, RecursionError):   # JSONDecodeError and UnicodeDecodeError are ValueErrors
            raise GatewayError("BAD_RESPONSE") from None

    def _error(self, status: int, raw: bytes, headers) -> GatewayError:
        try:
            detail = json.loads(raw).get("detail")
            code = detail.get("code") if isinstance(detail, dict) else None
        except (ValueError, RecursionError, AttributeError):
            code = None
        if status == 401:
            return GatewayError("AUTH_FAILED")
        if status == 429:
            return GatewayError("RATE_LIMITED", retry_after=_retry_after(headers))
        mapped = _BY_CODE.get((status, code)) or _BY_CODE.get((status, None))
        if mapped:
            return GatewayError(mapped)
        if status in (409, 502, 503, 504) or status >= 500:
            return GatewayError("UNREACHABLE")
        return GatewayError("BAD_RESPONSE")   # 3xx (a redirect is never followed), 411/422 request bugs, anything unexpected
