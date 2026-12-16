"""Typed operational readings, as the connector's own internal model.

These are NOT a description of EBO's wire format. The request/response shapes of GetValues, GetHistory and GetAlarmEvents
are unverified (no WSDL is available), so nothing here parses a SOAP response; whichever parser is written after the WSDL
is verified must produce these types. A missing timestamp is ``None`` and stays ``None``: it is never replaced.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class EwsReading:
    """One current value. ``sample_time`` is EBO's own sample time, or None when EBO supplied none."""
    id: str
    value: Any
    state: str | None = None
    sample_time: datetime | None = None


@dataclass(frozen=True)
class EwsHistoryRow:
    id: str
    sample_time: datetime | None
    value: Any
    state: str | None = None


@dataclass(frozen=True)
class EwsAlarm:
    """One alarm/event occurrence. ``alarm_id`` is EBO's own occurrence id when it has a stable one."""
    source_id: str
    transition: str | None
    occurred_at: datetime | None
    alarm_id: str | None = None
    priority: str | None = None
    text: str | None = None
