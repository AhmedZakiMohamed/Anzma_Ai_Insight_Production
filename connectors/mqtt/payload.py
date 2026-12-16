"""The MQTT payload convention this adapter reads. MQTT itself defines no payload, so this is a stated contract with the publisher:

    {"value": <number>, "timestamp": "<ISO-8601 with a zone, e.g. 2026-12-14T09:00:00Z>", "state": "<token, <=64 chars>"}

Anything else (not JSON, not an object, over 8 KiB, ``value`` missing, ``timestamp`` not a string) is an invalid payload. A timestamp
with no zone is kept as such so the shared engine drops it (``timestamp_zone_unknown``); nothing is repaired or defaulted here.
A numeric ``value`` that is not a finite float (overflow, infinity) is refused here as ``value_out_of_range``.
"""
from __future__ import annotations

import json
import math
from datetime import datetime
from typing import Any

MAX_PAYLOAD = 8192
MAX_STATE = 64


class PayloadError(ValueError):
    """A payload the adapter will not pass on. ``reason`` is the fixed token the run detail counts it under."""

    def __init__(self, message: str, reason: str = "invalid_payload"):
        super().__init__(message)
        self.reason = reason


def parse_payload(raw: bytes) -> tuple[Any, datetime | None, str | None]:
    """(value, sample_time or None, state or None). Raises ``PayloadError`` for a payload that is not the convention."""
    if len(raw) > MAX_PAYLOAD:
        raise PayloadError("payload too large")
    try:
        doc = json.loads(raw.decode("utf-8"), parse_constant=lambda _c: (_ for _ in ()).throw(ValueError("non-finite")))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise PayloadError("payload is not valid JSON") from None
    if not isinstance(doc, dict) or "value" not in doc:
        raise PayloadError("payload must be an object with a value")
    stamp, state = doc.get("timestamp"), doc.get("state")
    moment = None
    if stamp is not None:
        if not isinstance(stamp, str) or len(stamp) > 40:
            raise PayloadError("timestamp must be an ISO-8601 string")
        try:
            moment = datetime.fromisoformat(stamp.replace("Z", "+00:00") if stamp.endswith("Z") else stamp)
        except ValueError:
            raise PayloadError("timestamp is not ISO-8601") from None
    if state is not None and (not isinstance(state, str) or not 0 < len(state) <= MAX_STATE):
        raise PayloadError("state must be a short string")
    value = doc["value"]
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        # A number must convert to a finite float HERE: the shared engine does the same conversion and an int too large for a float
        # (a 400-digit value) would raise there and stop the whole instance. Strings and other types are passed on: the engine drops them.
        try:
            finite = math.isfinite(float(value))
        except OverflowError:
            finite = False
        if not finite:
            raise PayloadError("value is not a finite number in range", "value_out_of_range")
    return value, moment, state
