"""Request builders and response parsers for GetValues, GetHistory and GetAlarmEvents.

PURE: no network, no zeep import. Every name below was read from the saved lab WSDL with
``python -m connectors.ebo_ews wsdl-shape --wsdl-file`` (see DESIGN.md section 9). What the WSDL does NOT say is not assumed here:

* ``GetAlarmEvents`` has NO time-window and NO source filter (only PriorityFrom/To and Types), so the plan's 24 h window and
  row cap cannot be sent. The request needs an explicit non-empty filter (priority range / types); an empty one is refused. Any time window is applied client-side.
* ``GetHistory`` has no row-limit parameter, so ``OpsRequest.max_rows`` is not sent either.
* ``State`` is an integer with no documented vocabulary; it is passed on as ``str(int)`` and never interpreted here.
* ``Value`` is declared as a string; a plain decimal text becomes a float, anything else stays text (and is later dropped as
  ``value_not_numeric``). Nothing is guessed about boolean or enum text.
* A ``TimeStamp`` is passed through untouched (a naive datetime stays naive, a missing one stays ``None``). Whether it is the
  sample time is NOT established by the WSDL; ``normalize`` already refuses naive or missing times.
* Which of ``TimeStampOccurrence`` / ``TimeStampTransition`` is the event time is an unresolved semantic: the caller must choose.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, Mapping

from .ops_request import OpsRequest, RequestInvalid, validate_requests
from .readings import EwsAlarm, EwsHistoryRow, EwsReading

EWS_VERSION = "1.2"
_DECIMAL = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")


class WireShapeError(ValueError):
    """A response does not have the verified shape. Messages never contain ids, values or vendor text."""


# --------------------------------------------------------------------------- requests (zeep keyword arguments)
def request_kwargs(request: OpsRequest) -> dict[str, Any]:
    """The operation's keyword arguments, named exactly as in the verified WSDL. ``@metadata`` is left unset."""
    validate_requests([request])
    if request.operation == "GetValues":
        return {"version": EWS_VERSION, "GetValuesIds": {"Id": list(request.ids)}}
    if request.operation == "GetHistory":
        return {"version": EWS_VERSION,
                "GetHistoryParameter": {"Id": request.ids[0]},
                "GetHistoryFilter": {"TimeFrom": request.window_start, "TimeTo": request.window_end}}
    if request.operation == "GetAlarmEvents":
        # validate_requests has already refused a missing or empty filter. Both wrappers are REQUIRED request elements; only the
        # fields the caller set are sent. The WSDL has no time window or source filter: the window is applied client-side.
        f = request.alarm_filter
        flt: dict[str, Any] = {}
        if f.priority_from is not None:
            flt["PriorityFrom"] = f.priority_from
        if f.priority_to is not None:
            flt["PriorityTo"] = f.priority_to
        if f.types:
            flt["Types"] = {"Type": list(f.types)}
        return {"version": EWS_VERSION, "GetAlarmEventsParameter": {}, "GetAlarmEventsFilter": flt}
    raise RequestInvalid("operation is not one of the three approved read operations")


# --------------------------------------------------------------------------- helpers
def _lower(node: Any) -> dict[str, Any]:
    if node is None:
        return {}
    if not isinstance(node, Mapping):
        raise WireShapeError("expected an object")
    return {str(k).lower(): v for k, v in node.items()}


def _list(node: Any, key: str) -> list[Mapping[str, Any]]:
    """Repeated element ``key`` of an Array* wrapper; zeep gives a list, a single mapping or None."""
    inner = _lower(node).get(key.lower())
    if inner is None:
        return []
    items = inner if isinstance(inner, (list, tuple)) else [inner]
    if not all(isinstance(i, Mapping) for i in items):
        raise WireShapeError("expected a list of objects")
    return list(items)


def _text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _state(value: Any) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return str(int(value))
    except (TypeError, ValueError):
        return None


def _moment(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str) and value.strip():
        try:
            return datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


def _value(value: Any) -> Any:
    if isinstance(value, str) and _DECIMAL.fullmatch(value.strip()):
        return float(value.strip())
    return value


def _status(response: Mapping[str, Any], key: str) -> dict[str, Any]:
    return _lower(_lower(response).get(key.lower()))


def _more(status: Mapping[str, Any]) -> tuple[bool | None, bool]:
    flag = status.get("moredataavailable")
    return (flag if isinstance(flag, bool) else None), bool(_text(status.get("moredataref")))


def _error_rows(wrapper: Any) -> tuple[tuple[str, str], ...]:
    """(id, error code) per ErrorResult; the message text is reduced to a known code by the client's own rule and dropped."""
    from .client import _error_code    # local import: client imports this module lazily, never the other way at import time
    return tuple((str(r["id"]), _error_code(r.get("message")))
                 for r in (_lower(e) for e in _list(wrapper, "ErrorResult")) if r.get("id") is not None)


# --------------------------------------------------------------------------- responses
@dataclass(frozen=True)
class ValuesResult:
    readings: tuple[EwsReading, ...]
    errors: tuple[tuple[str, str], ...]          # (id, code) - SENSITIVE ids


@dataclass(frozen=True)
class HistoryResult:
    value_item_id: str | None
    unit: str | None
    type: str | None
    unit_reported: bool
    rows: tuple[EwsHistoryRow, ...]
    more_data_available: bool | None
    more_data_ref_present: bool                  # recorded, never followed here
    time_from: datetime | None
    time_to: datetime | None


@dataclass(frozen=True)
class AlarmsResult:
    alarms: tuple[EwsAlarm, ...]
    more_data_available: bool | None
    more_data_ref_present: bool
    last_update: datetime | None
    needs_refresh: bool | None


def parse_values(response: Any) -> ValuesResult:
    """GetValuesItems/ValueItem[]{Id, State, Value, TimeStamp} and GetValuesErrorResults/ErrorResult[]{Id, Message}."""
    if not isinstance(response, Mapping):
        raise WireShapeError("GetValues response is not an object")
    low = _lower(response)
    readings = []
    for rec in (_lower(r) for r in _list(low.get("getvaluesitems"), "ValueItem")):
        item_id = _text(rec.get("id"))
        if item_id is None:
            raise WireShapeError("a ValueItem has no Id")
        readings.append(EwsReading(id=item_id, value=_value(rec.get("value")), state=_state(rec.get("state")),
                                   sample_time=_moment(rec.get("timestamp"))))
    return ValuesResult(tuple(readings), _error_rows(low.get("getvalueserrorresults")))


def parse_history(response: Any) -> HistoryResult:
    """GetHistoryResponseStatus + GetHistoryHistoryRecords{ValueItemId, Unit, Type, List/HistoryRecord[]{Value, State, TimeStamp}}."""
    if not isinstance(response, Mapping):
        raise WireShapeError("GetHistory response is not an object")
    low = _lower(response)
    status = _lower(low.get("gethistoryresponsestatus"))
    records = _lower(low.get("gethistoryhistoryrecords"))
    item_id = _text(records.get("valueitemid"))
    rows = tuple(EwsHistoryRow(id=item_id or "", sample_time=_moment(_lower(r).get("timestamp")),
                               value=_value(_lower(r).get("value")), state=_state(_lower(r).get("state")))
                 for r in _list(records.get("list"), "HistoryRecord"))
    if rows and item_id is None:
        raise WireShapeError("history records without a ValueItemId")
    more, ref = _more(status)
    unit = _text(records.get("unit"))
    reported = unit is not None and unit.lower() != "none"
    return HistoryResult(item_id, unit if reported else None, _text(records.get("type")), reported, rows,
                         more, ref, _moment(status.get("timefrom")), _moment(status.get("timeto")))


def parse_alarms(response: Any, *, occurred_at_from: Literal["occurrence", "transition"]) -> AlarmsResult:
    """GetAlarmEventsAlarmEvents/AlarmEvent[]. ``occurred_at_from`` has NO default: the WSDL has two timestamps and does not say
    which is the event time, so the reviewer decides (see DESIGN.md section 9)."""
    if occurred_at_from not in ("occurrence", "transition"):
        raise ValueError("occurred_at_from must be 'occurrence' or 'transition'")
    if not isinstance(response, Mapping):
        raise WireShapeError("GetAlarmEvents response is not an object")
    low = _lower(response)
    status = _lower(low.get("getalarmeventsresponsestatus"))
    key = "timestampoccurrence" if occurred_at_from == "occurrence" else "timestamptransition"
    alarms = []
    for rec in (_lower(a) for a in _list(low.get("getalarmeventsalarmevents"), "AlarmEvent")):
        source = _text(rec.get("sourceid"))
        if source is None:
            raise WireShapeError("an AlarmEvent has no SourceID")
        alarms.append(EwsAlarm(source_id=source, transition=_state(rec.get("state")), occurred_at=_moment(rec.get(key)),
                               alarm_id=_text(rec.get("id")), priority=_state(rec.get("priority")), text=_text(rec.get("message"))))
    more, ref = _more(status)
    needs = status.get("needsrefresh")
    return AlarmsResult(tuple(alarms), more, ref, _moment(status.get("lastupdate")), needs if isinstance(needs, bool) else None)
