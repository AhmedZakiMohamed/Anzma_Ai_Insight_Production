"""Chat's fixed set of operational tools and the model's tool selection (private to the Chat box, Step 2).

The model picks ONE tool from ``REGISTRY`` and its arguments; nothing else. This module validates that selection against a
strict per-tool schema (unknown tool, extra keys, wrong types, bad enum values, a second call: all rejected) and resolves
relative periods in code. It never executes a tool and never touches a database: ``answers.py`` runs the validated call
through the existing read services (Analytics ``execute`` / ``chat_reads``). A rejected or failed selection is not an error
for the user: the caller falls back to the deterministic keyword routing.

Dates: explicit ``YYYY-MM-DD`` dates must appear in the user's question (the model may not invent them). A relative period is
one of ``PERIODS`` and is resolved here, in the building timezone (Config ``BUILDING_TIMEZONE``), never by the model.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from app.boxes.config.api import BUILDING_TIMEZONE
from app.boxes.model.api import load_prompt, model_options

ROUTER_PROMPT = load_prompt("chat_tool_router", 2)   # app/boxes/model/prompts/chat_tool_router.v2.txt

PERIODS = ("today", "yesterday", "last_7_days", "last_30_days", "this_month", "last_month")
SEVERITIES = ("warning", "info", "critical")        # "critical" is selectable so it is refused, not misfiled (KI-024)
METRICS = ("temperature", "humidity")
OFFLINE_SYSTEMS = ("NETWORKING", "CCTV")
_ISO = re.compile(r"(?<!\d)(\d{4}-\d{2}-\d{2})(?!\d)")
_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_TARGET = re.compile(r"(?:[^\W_]|[ \-.])+")         # letters/digits/space/-/. only: no % or _ (ILIKE wildcards)


class InvalidSelection(ValueError):
    """The model's tool call does not satisfy the registered schema. The message is for logs, never for the user."""


class ToolNotPermitted(PermissionError):
    """The registered tool is not allowed for this caller's scope."""


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    properties: dict[str, dict[str, Any]]
    required: tuple[str, ...] = ()
    scoped_ok: bool = False      # callable by a restricted (building/system scoped) user; only the Analytics tools are

    def declaration(self) -> dict[str, Any]:
        """The provider-neutral tool declaration sent to the Model box."""
        return {"name": self.name, "description": self.description,
                "parameters": {"type": "object", "properties": self.properties, "required": list(self.required)}}


_DATE_PROPS = {
    "start_date": {"type": "string", "description": "Inclusive ISO date YYYY-MM-DD, only if written in the question"},
    "end_date": {"type": "string", "description": "Inclusive ISO date YYYY-MM-DD, only if written in the question"},
    "period": {"type": "string", "enum": list(PERIODS), "description": "Relative period, only if the question has no explicit dates"},
    "building_code": {"type": "string", "description": "Building code, only if the question names one"},
}

REGISTRY: dict[str, ToolSpec] = {spec.name: spec for spec in (
    ToolSpec("analyze_after_hours_doors",
             "Count explicit physical door-open events after a local time (20:00 by default) in a date range.",
             dict(_DATE_PROPS), scoped_ok=True),
    ToolSpec("rank_offline_devices",
             "Rank devices by how often they went offline in a date range (history, not current state).",
             {**_DATE_PROPS, "system": {"type": "string", "enum": list(OFFLINE_SYSTEMS),
                                        "description": "NETWORKING or CCTV, only if the question names that system"}},
             scoped_ok=True),
    ToolSpec("count_alerts",
             "Count stored alert records, optionally only open ones or one severity, optionally in the last N hours.",
             {"severity": {"type": "string", "enum": list(SEVERITIES)},
              "open_only": {"type": "boolean", "description": "true when only open (unresolved) alerts are asked for"},
              "hours": {"type": "integer", "minimum": 1, "maximum": 168, "description": "Look-back window in hours"}}),
    ToolSpec("list_open_incidents", "List the currently open incidents, most severe first. Takes no arguments.", {}),
    ToolSpec("list_offline_cameras", "List the cameras that are offline right now (current state). Takes no arguments.", {}),
    ToolSpec("get_latest_reading",
             "Latest stored temperature or humidity reading of one asset or zone.",
             {"metric": {"type": "string", "enum": list(METRICS)},
              "target": {"type": "string", "description": "Asset or zone name, e.g. Server Room or CRAC Unit 1"}},
             required=("metric", "target")),
)}


def model_tools() -> list[dict[str, Any]]:
    return [spec.declaration() for spec in REGISTRY.values()]


def authorize(spec: ToolSpec, authorization: Any) -> None:
    """Raise ToolNotPermitted unless this caller may run the tool. A restricted caller gets only ``scoped_ok`` tools: the
    other tools read tables that carry no building/system filter."""
    if authorization is not None and not authorization.is_unrestricted and not spec.scoped_ok:
        raise ToolNotPermitted(spec.name)


# ---------------------------------------------------------------------------------------------------- argument validation
def _optional_str(args: dict, key: str, *, max_len: int = 64) -> str | None:
    value = args.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= max_len:
        raise InvalidSelection(f"{key} must be a short string")
    return value.strip()


def _optional_enum(args: dict, key: str, allowed: tuple[str, ...]) -> str | None:
    value = _optional_str(args, key)
    if value is None:
        return None
    value = value.lower() if allowed and allowed[0].islower() else value.upper()
    if value not in allowed:
        raise InvalidSelection(f"{key} must be one of {allowed}")
    return value


def _iso_date(args: dict, key: str) -> str | None:
    value = _optional_str(args, key, max_len=10)
    if value is None:
        return None
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise InvalidSelection(f"{key} must use YYYY-MM-DD")
    return value


def validate_arguments(name: str, args: Any) -> dict[str, Any]:
    """Strictly validate one tool call and return its cleaned arguments (None values dropped). Raises InvalidSelection."""
    spec = REGISTRY.get(name)
    if spec is None:
        raise InvalidSelection("unknown tool")
    if not isinstance(args, dict):
        raise InvalidSelection("arguments must be an object")
    args = {key: value for key, value in args.items() if value is not None}   # small models send null for "absent"
    extra = set(args) - set(spec.properties)
    if extra:
        raise InvalidSelection("unexpected arguments")
    missing = [key for key in spec.required if key not in args]
    if missing:
        raise InvalidSelection("missing required arguments")

    clean: dict[str, Any] = {}
    if name in ("analyze_after_hours_doors", "rank_offline_devices"):
        for key in ("start_date", "end_date"):
            if (value := _iso_date(args, key)) is not None:
                clean[key] = value
        if (value := _optional_enum(args, "period", PERIODS)) is not None:
            clean["period"] = value
        if (value := _optional_str(args, "building_code")) is not None:
            clean["building_code"] = value
        if name == "rank_offline_devices" and (value := _optional_enum(args, "system", OFFLINE_SYSTEMS)) is not None:
            clean["system"] = value
    elif name == "count_alerts":
        if (value := _optional_enum(args, "severity", SEVERITIES)) is not None:
            clean["severity"] = value
        flag = args.get("open_only")
        if flag is not None:
            if not isinstance(flag, bool):
                raise InvalidSelection("open_only must be a boolean")
            clean["open_only"] = flag
        hours = args.get("hours")
        if hours is not None:
            if isinstance(hours, str) and hours.strip().isdigit():
                hours = int(hours)
            if isinstance(hours, bool) or not isinstance(hours, int) or not 1 <= hours <= 168:
                raise InvalidSelection("hours must be an integer from 1 to 168")
            clean["hours"] = hours
    elif name == "get_latest_reading":
        clean["metric"] = _optional_enum(args, "metric", METRICS)
        target = _optional_str(args, "target")
        if target is None or not _TARGET.fullmatch(target):
            raise InvalidSelection("target must be a plain asset or zone name")
        clean["target"] = target
    return clean


# ------------------------------------------------------------------------------------------------------------- dates
def today_local(now: datetime | None = None) -> date:
    """Today's date in the building timezone (Config), the anchor for every relative period."""
    zone = ZoneInfo(BUILDING_TIMEZONE)
    return (now.astimezone(zone) if now is not None else datetime.now(zone)).date()


def resolve_period(period: str, today: date) -> tuple[date, date]:
    """A supported relative period -> inclusive (start, end) local dates. Pure arithmetic, no model involved."""
    if period == "today":
        return today, today
    if period == "yesterday":
        return today - timedelta(days=1), today - timedelta(days=1)
    if period == "last_7_days":
        return today - timedelta(days=6), today
    if period == "last_30_days":
        return today - timedelta(days=29), today
    if period == "this_month":
        return today.replace(day=1), today
    if period == "last_month":
        last_day = today.replace(day=1) - timedelta(days=1)
        return last_day.replace(day=1), last_day
    raise InvalidSelection("unsupported period")


def explicit_dates(text: str) -> list[str]:
    """YYYY-MM-DD tokens written in the question, in order (Arabic-Indic digits accepted)."""
    return _ISO.findall(text.translate(_DIGITS))


def resolve_dates(text: str, args: dict[str, Any], today: date) -> tuple[date, date] | None:
    """The inclusive date range for an analytics tool, or None when the question gave no usable period (ask the user).

    Explicit dates in the question are authoritative and any model date must equal them; else a supported ``period`` is
    resolved here; a model date that is in neither is invented, so the whole selection is rejected."""
    found = explicit_dates(text)
    given = {key: args[key] for key in ("start_date", "end_date") if key in args}
    try:
        if len(found) >= 2:
            if any(given.get(key, found[i]) != found[i] for i, key in enumerate(("start_date", "end_date"))):
                raise InvalidSelection("tool dates must match the dates written in the question")
            return date.fromisoformat(found[0]), date.fromisoformat(found[1])
        if len(found) == 1 and given and set(given.values()) == {found[0]}:
            return date.fromisoformat(found[0]), date.fromisoformat(found[0])
        if "period" in args:
            return resolve_period(args["period"], today)
    except ValueError as exc:                      # an impossible calendar date such as 2026-02-31
        raise InvalidSelection("invalid calendar date") from exc
    if given:
        raise InvalidSelection("tool dates are not written in the question")
    return None


# ---------------------------------------------------------------------------------------------------------- selection
@dataclass(frozen=True)
class Selection:
    """``status``: tool (a validated call), none (the model chose no tool), invalid (rejected selection) or
    unavailable (the model call failed; ``reason`` is the exception type name only)."""
    status: str
    tool: str | None = None
    args: dict[str, Any] = field(default_factory=dict)
    reason: str | None = None


def select_tool(text: str, provider: Any) -> Selection:
    """Ask the model for one tool call. Never raises; never executes anything."""
    try:
        reply = provider.complete(
            messages=[{"role": "system", "content": ROUTER_PROMPT}, {"role": "user", "content": text}],
            tools=model_tools(), options=model_options("chat_tool_router"))
    except Exception as exc:   # typed ModelError (unavailable, timeout, malformed) or a provider bug: same fallback (G-79)
        return Selection("unavailable", reason=type(exc).__name__)
    try:
        calls = tuple(getattr(reply, "tool_calls", ()) or ())
        if not calls:
            return Selection("none")
        if len(calls) != 1:
            return Selection("invalid", reason="more than one tool call")
        return Selection("tool", calls[0].name, validate_arguments(calls[0].name, calls[0].arguments))
    except InvalidSelection as exc:
        return Selection("invalid", reason=str(exc))
    except Exception as exc:   # a malformed reply object
        return Selection("invalid", reason=type(exc).__name__)
