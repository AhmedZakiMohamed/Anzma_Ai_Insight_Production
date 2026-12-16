"""Protocol-independent retry arithmetic. The caller owns the transport and the sleeping (so a test can patch ``time.sleep``).

Nothing here retries anything: it only decides whether a status is transient and how long to wait.
"""
from __future__ import annotations

from typing import Any

MAX_BACKOFF_SECONDS = 8


def is_retryable_http_status(status: int) -> bool:
    """Rate limiting and server errors are transient; every other status is final."""
    return status == 429 or 500 <= status <= 599


def backoff_seconds(attempt: int) -> float:
    """Exponential backoff 1, 2, 4, 8 ... capped at ``MAX_BACKOFF_SECONDS``."""
    return min(2 ** attempt, MAX_BACKOFF_SECONDS)


def retry_delay_seconds(attempt: int, headers: Any = None) -> float:
    """Backoff for ``attempt``, or the server's ``Retry-After`` seconds when it sent a usable one (capped), never negative."""
    delay = backoff_seconds(attempt)
    try:
        delay = min(float(headers.get("Retry-After", delay)), MAX_BACKOFF_SECONDS)
    except (AttributeError, TypeError, ValueError):
        pass
    return max(0, delay)
