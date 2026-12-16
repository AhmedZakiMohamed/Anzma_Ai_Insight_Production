"""Construction and validation of the read-only operational probe requests (GetValues / GetHistory / GetAlarmEvents).

This module is PURE: it builds and validates transport-neutral request descriptions and the budgets of
``docs/plans/specs/ebo-operational/live-probe-plan.md``. It sends nothing and knows nothing about SOAP. Mapping a request
onto the server's own WSDL parameter names happens at call time in ``client.py`` and is refused while the shape is unverified.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

PHASE2_READ_OPERATIONS = frozenset({"GetValues", "GetHistory", "GetAlarmEvents"})

# Budgets and stop thresholds from the live-probe plan (sections 2, 4 and 8). Changing one needs a new approval.
MAX_SOAP_OPERATIONS = 3
MAX_RETRIES_PER_OPERATION = 1          # only after a TIMEOUT
MAX_SOAP_REQUESTS = MAX_SOAP_OPERATIONS * (1 + MAX_RETRIES_PER_OPERATION)   # 6
MAX_HTTP_EXCHANGES = MAX_SOAP_REQUESTS + 1                                  # plus the one optional WSDL GET
REQUEST_TIMEOUT_SECONDS = 30.0
RETRY_PAUSE_SECONDS = 5.0
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
VALUE_IDS = 5
HISTORY_IDS = 1
HISTORY_WINDOW = timedelta(hours=1)
HISTORY_END_LAG = timedelta(minutes=5)
ALARM_WINDOW = timedelta(hours=24)
ROW_CAP_TARGET = 100                    # applied only where the verified WSDL offers a row-limit parameter


class RequestInvalid(ValueError):
    """A probe request breaks the plan's budgets. Messages never contain an id."""


@dataclass(frozen=True)
class AlarmFilter:
    """The only filter fields the verified WSDL offers for GetAlarmEvents. At least one must be set EXPLICITLY (by Ahmed Zaki);
    there is no default, because the WSDL has no time window or source filter and an empty filter is unbounded."""
    priority_from: int | None = None
    priority_to: int | None = None
    types: tuple[str, ...] = ()

    @property
    def empty(self) -> bool:
        return self.priority_from is None and self.priority_to is None and not self.types


@dataclass(frozen=True)
class OpsRequest:
    operation: str
    ids: tuple[str, ...] = ()               # SENSITIVE
    window_start: datetime | None = None    # timezone-aware UTC
    window_end: datetime | None = None
    max_rows: int | None = None
    alarm_filter: AlarmFilter | None = None   # GetAlarmEvents only
    single: bool = False                      # GetValues only: the single-point probe (exactly ONE id instead of five)


def build_requests(value_ids: tuple[str, ...], history_id: str | None, now: datetime,
                   alarm_filter: AlarmFilter | None = None) -> list[OpsRequest]:
    """GetValues (5 ids), GetHistory (1 id, 1 h ending now-5 min; omitted when there is no candidate), and GetAlarmEvents ONLY when an
    explicit non-empty ``alarm_filter`` is given (the 24 h window is then applied client-side; the WSDL cannot send it)."""
    if now.tzinfo is None:
        raise RequestInvalid("now must be timezone-aware")
    now = now.astimezone(timezone.utc)
    requests = [OpsRequest("GetValues", ids=tuple(value_ids))]
    if history_id is not None:
        requests.append(_history_request(history_id, now))
    if alarm_filter is not None:
        requests.append(OpsRequest("GetAlarmEvents", window_start=now - ALARM_WINDOW, window_end=now, max_rows=ROW_CAP_TARGET,
                                   alarm_filter=alarm_filter))
    validate_requests(requests)
    return requests


def build_single_value_request(value_id: str) -> list[OpsRequest]:
    """Single-point probe: exactly ONE GetValues request with ONE id. Nothing else is built; the five-id rule of the normal probe is unchanged."""
    requests = [OpsRequest("GetValues", ids=(value_id,), single=True)]
    validate_requests(requests)
    return requests


def _history_request(history_id: str, now: datetime) -> OpsRequest:
    end = now - HISTORY_END_LAG
    return OpsRequest("GetHistory", ids=(history_id,), window_start=end - HISTORY_WINDOW, window_end=end, max_rows=ROW_CAP_TARGET)


def build_history_request(history_id: str, now: datetime) -> list[OpsRequest]:
    """History-only probe: exactly ONE GetHistory request, one id, a ONE-HOUR window ending now-5 min (UTC). Nothing else is built."""
    if now.tzinfo is None:
        raise RequestInvalid("now must be timezone-aware")
    requests = [_history_request(history_id, now.astimezone(timezone.utc))]
    validate_requests(requests)
    return requests


def validate_requests(requests: list[OpsRequest]) -> None:
    if not 1 <= len(requests) <= MAX_SOAP_OPERATIONS:
        raise RequestInvalid("a probe has between one and three operations")
    names = [r.operation for r in requests]
    if len(set(names)) != len(names):
        raise RequestInvalid("each operation may appear once")
    for r in requests:
        if r.operation not in PHASE2_READ_OPERATIONS:
            raise RequestInvalid("operation is not one of the three approved read operations")
        for moment in (r.window_start, r.window_end):
            if moment is not None and (moment.tzinfo is None or moment.utcoffset() != timedelta(0)):
                raise RequestInvalid("windows must be timezone-aware UTC")
        if len(set(r.ids)) != len(r.ids) or any(not i or len(i) > 1024 for i in r.ids):
            raise RequestInvalid("ids must be unique, non-empty and at most 1024 characters")
        if r.operation == "GetValues":
            if r.single and len(r.ids) != 1:
                raise RequestInvalid("a single-point GetValues takes exactly one id")
            if not r.single and len(r.ids) != VALUE_IDS or r.window_start or r.window_end:
                raise RequestInvalid(f"GetValues takes exactly {VALUE_IDS} ids (or one, in the single-point probe) and no window")
        elif r.operation == "GetHistory":
            if len(r.ids) != HISTORY_IDS or r.window_start is None or r.window_end is None:
                raise RequestInvalid("GetHistory takes exactly one id and a window")
            if r.window_end - r.window_start != HISTORY_WINDOW:
                raise RequestInvalid("the GetHistory window is exactly one hour")
        else:
            if r.ids or r.window_start is None or r.window_end is None:
                raise RequestInvalid("GetAlarmEvents takes a window and no ids")
            f = r.alarm_filter
            if f is None or f.empty:
                raise RequestInvalid("GetAlarmEvents needs an explicit non-empty filter (an empty one is unbounded)")
            if any(v is not None and (not isinstance(v, int) or isinstance(v, bool)) for v in (f.priority_from, f.priority_to)) or \
                    (f.priority_from is not None and f.priority_to is not None and f.priority_from > f.priority_to) or \
                    any(not t or len(t) > 128 for t in f.types):
                raise RequestInvalid("the alarm filter is malformed")
            if not timedelta(0) < r.window_end - r.window_start <= ALARM_WINDOW:
                raise RequestInvalid("the GetAlarmEvents window is at most 24 hours")
        if r.max_rows is not None and not 1 <= r.max_rows <= ROW_CAP_TARGET:
            raise RequestInvalid(f"the row cap is at most {ROW_CAP_TARGET}")
