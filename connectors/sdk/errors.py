"""Common connector error taxonomy (additive).

``ErrorCategory`` says WHAT kind of failure happened in vendor-neutral terms; ``ConnectorFailure`` carries it with a safe message
and redacted adapter-specific diagnostics. Nothing here ever holds a credential: diagnostics are redacted on construction.
"""
from __future__ import annotations

import json
import re
import socket
from enum import Enum
from typing import Any, Iterable, Mapping


class ErrorCategory(str, Enum):
    AUTHENTICATION = "AUTHENTICATION"            # the source rejected the credentials
    AUTHORIZATION = "AUTHORIZATION"              # authenticated, but not allowed to read this
    CONNECTION = "CONNECTION"                    # source unreachable / transport failure
    TIMEOUT = "TIMEOUT"
    RATE_LIMITED = "RATE_LIMITED"
    PROTOCOL = "PROTOCOL"                        # the source answered in a way the protocol does not allow
    INVALID_SOURCE_DATA = "INVALID_SOURCE_DATA"  # well-formed protocol, unusable content (bad value, missing timestamp, ...)
    UNSUPPORTED_CAPABILITY = "UNSUPPORTED_CAPABILITY"
    MAPPING_REJECTED = "MAPPING_REJECTED"        # an approved Site Mapping does not allow the reading
    CORE_REJECTED = "CORE_REJECTED"              # Core ingestion refused the record or batch
    UNCLASSIFIED = "UNCLASSIFIED"                # honest "not known"; never guessed into another category


_RETRYABLE = frozenset({ErrorCategory.CONNECTION, ErrorCategory.TIMEOUT, ErrorCategory.RATE_LIMITED})


def default_retryable(category: ErrorCategory) -> bool:
    """Whether retrying the SAME request can reasonably succeed. Authentication, authorization and data errors never are."""
    return category in _RETRYABLE


_SENSITIVE_KEY = re.compile(r"pass(word|wd)?|secret|token|authorization|api[_-]?key|credential|cookie|session|bearer", re.I)
_PATTERNS = (
    (re.compile(r"(?i)\b(bearer|basic|digest)\s+[A-Za-z0-9._~+/=:-]{6,}"), r"\1 [redacted]"),
    (re.compile(r"(?i)\b(azk_[A-Za-z0-9_-]{6,})"), "[redacted]"),
    (re.compile(r"(?i)([a-z][a-z0-9+.-]*://)[^/\s:@]+(:[^/\s@]*)?@"), r"\1[redacted]@"),
    (re.compile(r"(?i)([?&;](?:[a-z_]*(?:token|key|secret|pass(?:word)?|sig(?:nature)?)[a-z_]*)=)[^&\s]+"), r"\1[redacted]"),
)
MAX_TEXT = 500


def redact_text(text: str, sensitive: Iterable[str] = ()) -> str:
    """Remove credentials from free text: auth headers, URL user-info, secret-looking query values, any ``sensitive`` string.

    ``sensitive`` is how a caller masks exact identifiers it knows are sensitive (a password, a point id, a host name).
    """
    out = str(text)
    for value in sorted({s for s in sensitive if isinstance(s, str) and s}, key=len, reverse=True):
        out = out.replace(value, "[redacted]")
    for pattern, repl in _PATTERNS:
        out = pattern.sub(repl, out)
    return out[:MAX_TEXT]


def redact_details(details: Mapping[str, Any] | None, sensitive: Iterable[str] = ()) -> dict[str, Any]:
    """Keep adapter-specific diagnostics (scalars only), redacting sensitive keys and secret-looking text."""
    sensitive = tuple(sensitive)
    clean: dict[str, Any] = {}
    for key, value in (details or {}).items():
        key = str(key)[:64]
        if _SENSITIVE_KEY.search(key):
            clean[key] = "[redacted]"
        elif isinstance(value, bool) or value is None or isinstance(value, (int, float)):
            clean[key] = value
        elif isinstance(value, str):
            clean[key] = redact_text(value, sensitive)
        else:
            clean[key] = f"<{type(value).__name__}>"   # structured values are not carried: they could hold anything
    return clean


class ConnectorFailure(Exception):
    """A classified connector failure. ``message`` and ``diagnostics`` are redacted at construction."""

    def __init__(self, category: ErrorCategory, message: str, *, retryable: bool | None = None,
                 diagnostics: Mapping[str, Any] | None = None, sensitive: Iterable[str] = ()):
        if not isinstance(category, ErrorCategory):
            raise TypeError("category must be an ErrorCategory")
        self.category = category
        self.message = redact_text(message, sensitive)
        self.retryable = default_retryable(category) if retryable is None else bool(retryable)
        self.diagnostics = redact_details(diagnostics, sensitive)
        super().__init__(f"{category.value}: {self.message}")


class UnsupportedCapability(ConnectorFailure):
    def __init__(self, capability: str):
        super().__init__(ErrorCategory.UNSUPPORTED_CAPABILITY, f"capability {capability} is not supported by this adapter",
                         diagnostics={"capability": capability})


def classify_http_status(status: int) -> ErrorCategory:
    """Vendor-neutral meaning of an HTTP status for a read request."""
    if status == 401:
        return ErrorCategory.AUTHENTICATION
    if status == 403:
        return ErrorCategory.AUTHORIZATION
    if status in (408, 504):
        return ErrorCategory.TIMEOUT
    if status == 429:
        return ErrorCategory.RATE_LIMITED
    if status in (501, 405):
        return ErrorCategory.UNSUPPORTED_CAPABILITY
    if status in (502, 503):
        return ErrorCategory.CONNECTION
    if 400 <= status <= 599:
        return ErrorCategory.PROTOCOL
    return ErrorCategory.UNCLASSIFIED


_HTTP_IN_TEXT = re.compile(r"\bHTTP (\d{3})\b")


def classify_exception(exc: BaseException) -> ErrorCategory:
    """Best-effort category for an exception from an adapter that predates the taxonomy.

    Order: an explicit ``ConnectorFailure``/``category`` attribute; then Python's own timeout/connection/decoding types; then an
    ``HTTP nnn`` status in the message. Anything else is ``UNCLASSIFIED`` (never guessed).
    """
    category = getattr(exc, "category", None)
    if isinstance(category, ErrorCategory):
        return category
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return ErrorCategory.TIMEOUT
    if isinstance(exc, (ConnectionError, OSError)):
        return ErrorCategory.CONNECTION
    if isinstance(exc, (json.JSONDecodeError, UnicodeDecodeError)):
        return ErrorCategory.INVALID_SOURCE_DATA
    match = _HTTP_IN_TEXT.search(str(exc))
    if match:
        return classify_http_status(int(match.group(1)))
    return ErrorCategory.UNCLASSIFIED
