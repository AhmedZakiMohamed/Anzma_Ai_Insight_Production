"""Chat's one typed Discovery tool ``discovery_assets_and_gaps`` (private to the Chat box): what discovery found in the caller's
buildings, from the same merged tree per building as the dashboard's building tree, so the counts agree.

Deterministic and read-only: every count comes from the Discovery public API (``site_tree``, ``source_health``, ``gaps``; no write
method is called) and the in-scope source list from Ingestion's ``source_status``; the Container hands both in (Chat may not import
either box). Permission and scope are the connector-status routes' rule: ``sources.view`` with a building-wide scope row; an unknown or
out-of-scope source or building is "not found" (no oracle). A caller who does not hold every building sees only sources Discovery confirms
as single-building (``single_building_run``); one that a new run changed during the read is left out, and nothing says it exists.
No model is involved: the question is routed by keyword, and names, systems, floor and building numbers and ids (untrusted vendor text;
vendor paths are never returned) appear only as data fields of the result, never in the answer text or a prompt. No run = insufficient
data ("Discovery has not run yet", the estate page's words); "verified" is exactly Discovery's ``source_health().healthy`` for the run the
tree was built from; anything else, a failed read included, is reported as NOT verified, never as healthy or as zero.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Callable

from app.boxes.chat.errors import ChatScopeRequired, ChatUnavailable
from app.boxes.chat.impl.tool_router import InvalidSelection, ToolSpec

log = logging.getLogger("anzma.chat")

TOOL_NAME = "discovery_assets_and_gaps"
VIEWS = ("summary", "gaps")
DEFAULT_LIMIT, MAX_LIMIT = 20, 100
MAX_SOURCES = 50                                   # merged per building: the same cap as the dashboard's tree, so the counts agree
MAX_BUILDINGS = 10                                 # trees read per answer; with more buildings the user picks one
_SOURCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")   # the connector routes' source_code pattern
SPEC = ToolSpec(TOOL_NAME, "What discovery found in your buildings (floors, rooms, devices, systems) or its gaps.",
                {"source_code": {"type": "string", "description": "One data source code, only if the question names it"},
                 "view": {"type": "string", "enum": list(VIEWS)},
                 "limit": {"type": "integer", "minimum": 1, "maximum": MAX_LIMIT}})
COLUMNS = {
    "summary": ("building_code", "building", "floor", "floor_names", "rooms", "devices", "devices_per_system"),   # one row per floor
    "gaps": ("source_code", "external_id", "name", "reason"),       # never the vendor path (design doc: routes return none)
}
_ROUTE = re.compile(r"\b(?:discover|discovery|(?:ال)?اكتشاف)\b")   # whole words only: "gap" or "assets" alone never routes here
_DENIED = "Your role must allow viewing data sources for a whole building."


def is_question(low: str) -> bool:
    return _ROUTE.search(low) is not None


def validate_arguments(args: Any) -> dict[str, Any]:
    """The typed parameters, strictly: unknown keys, a malformed source code, an unknown view or a limit outside 1..MAX_LIMIT are
    rejected (InvalidSelection). The building is never an argument: it comes from the caller's scope."""
    if not isinstance(args, dict):
        raise InvalidSelection("arguments must be an object")
    if set(args) - set(SPEC.properties):
        raise InvalidSelection("unexpected arguments")
    code, view, limit = args.get("source_code"), args.get("view", "summary"), args.get("limit", DEFAULT_LIMIT)
    if code is not None and not (isinstance(code, str) and _SOURCE.fullmatch(code)):
        raise InvalidSelection("source_code must be a data source code")
    if not isinstance(view, str) or view not in VIEWS:
        raise InvalidSelection(f"view must be one of {VIEWS}")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_LIMIT:
        raise InvalidSelection(f"limit must be an integer from 1 to {MAX_LIMIT}")
    return {"source_code": code, "view": view, "limit": limit}


def building_scope(authorization: Any) -> frozenset[int] | None:
    """Building ids the caller may see; None = every building (also with no authorization: auth off or the deployment token, as
    everywhere in Chat). Same rule as ``app/api/connector_status_api.py``. Raises ChatScopeRequired."""
    if authorization is None:
        return None
    if not authorization.allows("sources.view"):
        raise ChatScopeRequired(_DENIED)
    rows = [s for s in authorization.for_permissions(("sources.view",)).scopes if s.system_type_code is None]
    if any(s.building_id is None for s in rows):
        return None
    if not rows:
        raise ChatScopeRequired(_DENIED)
    return frozenset(s.building_id for s in rows)


def _error(exc: Exception) -> str:
    """The fixed error code only, never driver text."""
    log.warning("chat discovery read failed: %s", type(exc).__name__)
    code = getattr(exc, "code", None)
    return code if isinstance(code, str) else type(exc).__name__


def _gaps(discovery, code: str) -> list:
    try:
        return discovery.gaps(code)
    except Exception as exc:
        if getattr(exc, "code", None) != "NO_DISCOVERY_RUN":
            raise
        return []


def _number(group: dict) -> str | None:
    """The client's number; one Anzma assigned is marked, as on the dashboard."""
    assigned = group["number"] is not None and all(i["number_assigned"] for i in group["items"])
    return f"{group['number']} (number given by Anzma)" if assigned else group["number"]


def _unread(building: str, codes: list[str], error: str) -> tuple[dict, list[dict], list[dict]]:
    return ({"building_code": building, "read_error": error, "truncated": False, "counts": None, "systems": []},
            [{"source_code": c, "building_code": building, "discovery_status": "unverified", "last_error_code": None, "run_id": None,
              "data_as_of": None, "run_complete": None, "test_data": None, "verified": False, "read_error": error} for c in codes], [])


def _read_building(discovery, building: str, codes: list[str], view: str, confirmed: dict[str, int] | None
                   ) -> tuple[dict, list[dict], list[dict]] | None:
    """(building, its sources, rows) from one merged tree; None when no source is left to show. Same rule as the dashboard's tree
    (``dashboards/impl/estate.py`` ``tree``; Chat may not import that box)."""
    truncated, codes = len(codes) > MAX_SOURCES, codes[:MAX_SOURCES]
    try:
        # read before the tree: a tree still at the confirmed run proves these gaps were not from a newer one
        gaps = {c: _gaps(discovery, c) for c in codes} if view == "gaps" else {}
        while True:
            tree = discovery.site_tree(codes)
            moved = {s["source_code"] for s in tree["sources"] if confirmed is not None and s["run_id"] != confirmed.get(s["source_code"])}
            if not moved:
                break
            codes = [c for c in codes if c not in moved]   # ends: the list only shrinks
            if not codes:
                return None
        health = {c: discovery.source_health(c) for c in codes}    # the one healthy rule, owned by Discovery
    except Exception as exc:
        return _unread(building, codes, _error(exc))
    sources, evidence = [], {}
    for head in tree["sources"]:
        code, run_id = head["source_code"], head["run_id"]
        h = health[code]
        as_of = None if run_id is None else head["created_at"].isoformat()
        sources.append({"source_code": code, "building_code": building, "discovery_status": h.discovery.status,
                        "last_error_code": h.discovery.last_error_code, "run_id": run_id, "data_as_of": as_of,
                        "run_complete": head["complete"], "test_data": head["test_data"],
                        # a run that landed between the two reads was not the one judged: never verified
                        "verified": run_id is not None and h.healthy and h.run is not None and h.run.run_id == run_id})
        if run_id is not None:
            evidence[code] = {"kind": "discovery_run", "source_code": code, "run_id": run_id, "data_as_of": as_of}
    info = {"building_code": building, "truncated": truncated, "counts": None, "systems": []}
    if not evidence:   # nothing ran: no numbers, not zeros
        return info, sources, []
    floors = [(b, f) for b in tree["buildings"] for f in b["floors"]]
    info.update(systems=[{"name": s["name"], "device_count": s["device_count"]} for s in tree["systems"]],
                counts={"floors": len(floors), "rooms": sum(f["room_count"] for _, f in floors),
                        "devices": sum(f["device_count"] for _, f in floors), "systems found": len(tree["systems"]),
                        "needs placing": len(tree["needs_placing"]), "unlabelled": len(tree["unlabelled"])})
    if view == "gaps":
        return info, sources, [{"source_code": c, "external_id": g.external_id, "name": g.name, "reason": g.reason, "evidence": [evidence[c]]}
                               for c in evidence for g in gaps[c]]
    # names and systems joined to one string: chat-widget.js shows no list of plain strings
    return info, sources, [{"building_code": building, "building": _number(b), "floor": _number(f), "floor_names": ", ".join(f["names"]),
                            "rooms": f["room_count"], "devices": f["device_count"],
                            "devices_per_system": ", ".join(f"{name} {n}" for name, n in f["devices_per_system"].items()),
                            "evidence": list(evidence.values())} for b, f in floors]


def run_tool(arguments: Any, *, discovery, sources: dict[str, str], limitations: tuple[str, ...] = (),
             confirmed: dict[str, int] | None = None, unchecked: dict[str, str] | None = None) -> dict[str, Any]:
    """The typed tool over the caller's in-scope ``sources`` (source code -> building code): validated arguments -> the structured
    result (every row carries its run evidence). For a caller of some buildings only: ``confirmed`` (source -> run id) and
    ``unchecked`` (building -> error code) where a source could not be checked: that building gets no numbers. ``status``: COMPLETE
    (every source read, merged and verified), PARTIAL, or INSUFFICIENT_DATA (no run readable). Raises InvalidSelection."""
    args = validate_arguments(arguments)
    notes, named, unchecked = list(limitations), args["source_code"], unchecked or {}
    if named is not None:   # one source: its own tree only
        sources, unchecked = {c: b for c, b in sources.items() if c == named}, {}
        if not sources:
            notes.append("The data source was not found in your scope.")
    codes = sorted({*sources.values(), *unchecked})
    skipped = len(codes) > MAX_BUILDINGS
    if skipped:
        notes.append(f"Only the first {MAX_BUILDINGS} of {len(codes)} buildings were read; pick one building to see another.")
    buildings, per_source, rows = [], [], []
    for building in codes[:MAX_BUILDINGS]:
        found = (_unread(building, [], unchecked[building]) if building in unchecked else
                 _read_building(discovery, building, sorted(c for c, b in sources.items() if b == building), args["view"], confirmed))
        if found is not None:
            buildings.append(found[0])
            per_source += found[1]
            rows += found[2]
    read = [s for s in per_source if s["run_id"] is not None]
    whole = not skipped and not any(b["truncated"] or b.get("read_error") for b in buildings) and all(s["verified"] for s in per_source)
    if len(rows) > args["limit"]:
        notes.append(f"Showing {args['limit']} of {len(rows)} rows.")
    # columns as {key, label} objects: chat-widget.js renders only columns with a string .key
    return {"tool": TOOL_NAME, "parameters": args, "status": "INSUFFICIENT_DATA" if not read else "COMPLETE" if whole else "PARTIAL",
            "data_as_of": min((s["data_as_of"] for s in read), default=None), "buildings": buildings, "sources": per_source,
            "columns": [{"key": k, "label": k.replace("_", " ")} for k in COLUMNS[args["view"]]], "rows": rows[:args["limit"]], "total_rows": len(rows),
            "truncated": len(rows) > args["limit"], "limitations": notes}


def _building_line(b: dict, sources: list[dict], named: str | None) -> str:
    where = f"Building {b['building_code']}" + (f" (tree of source {named} only, not the whole building)" if named else "")
    if b.get("read_error"):
        return f"{where}: NOT verified, discovery could not be read ({b['read_error']}); no numbers to show."
    if b["counts"] is None:
        return f"{where}: insufficient data, no discovery run to count."
    line = f"{where}: " + ", ".join(f"{k} {n}" for k, n in b["counts"].items()) + "."
    if b["truncated"]:
        line += f" Only the first {MAX_SOURCES} sources of this building are merged."
    if not all(s["verified"] for s in sources if s["building_code"] == b["building_code"]):
        line += " Not every source is verified; treat these numbers as unconfirmed."
    return line


def _source_line(s: dict) -> str:
    error = f", error {s['last_error_code']}" if s["last_error_code"] else ""
    if s["run_id"] is None:
        why = f"discovery could not be read ({s['read_error']})" if s.get("read_error") else "Discovery has not run yet"
        return f"{s['source_code']}: insufficient data, {why} (discovery status {s['discovery_status']}{error})."
    trust = "verified" if s["verified"] else (f"NOT verified (discovery status {s['discovery_status']}{error}"
                                              f"{', listing incomplete' if not s['run_complete'] else ''})")
    mark = "TEST DATA, not a customer site. " if s["test_data"] else ""
    return f"{mark}{s['source_code']}: run {s['run_id']} at {s['data_as_of']}, {trust}."


def answer_question(low: str, body, *, discovery, source_status: Callable[..., list[dict]], identity, authorization
                    ) -> tuple[str, dict[str, Any], list[dict[str, str]]]:
    """A keyword-routed question -> (answer text, structured result, citations). Raises ChatScopeRequired (no ``sources.view`` or
    no building-wide scope), ChatUnavailable (the source list or building lookup failed)."""
    scope = building_scope(authorization)
    every_building = scope is None                 # before a picked building narrows it: the dashboard's all_buildings
    notes: tuple[str, ...] = ()
    try:
        if body.building_code:
            building_id = identity.building_id(body.building_code)
            if building_id is None or (scope is not None and building_id not in scope):
                notes, scope = ("The building was not found in your scope.",), frozenset()
            else:
                scope = frozenset({building_id})
        sources = {r["source_code"]: r["building_code"] for r in source_status(building_ids=scope)} if scope != frozenset() else {}
    except Exception as exc:
        log.warning("chat discovery source list failed: %s", type(exc).__name__)
        raise ChatUnavailable("Database unavailable") from None
    confirmed, unchecked = None, {}
    if not every_building:   # only sources confirmed single-building
        confirmed = {}
        for code, building in sources.items():
            try:
                if (run_id := discovery.single_building_run(code)) is not None:
                    confirmed[code] = run_id
            except Exception as exc:
                unchecked[building] = _error(exc)
        sources = {c: b for c, b in sources.items() if c in confirmed}
    gaps_only = ("gap" in low or "فجو" in low) and "asset" not in low and "أصول" not in low
    args: dict[str, Any] = {"view": "gaps" if gaps_only else "summary"}
    named = next((c for c in sources if re.search(rf"(?<![\w.-]){re.escape(c.lower())}(?![\w.-])", low)), None)
    if named:
        args["source_code"] = named
    result = run_tool(args, discovery=discovery, sources=sources, limitations=notes, confirmed=confirmed, unchecked=unchecked)
    # shortcut: English wording only, also in Arabic replies; add Arabic after a native review
    lines = [f"Discovery ({result['parameters']['view']}, latest run per source) for {len(result['sources'])} data source(s) "
             f"in your scope{' in building ' + body.building_code if body.building_code and not notes else ''}."]
    if not result["buildings"]:
        lines.append("Insufficient data: no data source with discovery was found in your scope.")
    elif all(b["counts"] is None and not b.get("read_error") for b in result["buildings"]):
        lines.append("Insufficient data: Discovery has not run yet for any data source in your scope; there is no estate to show.")
    lines += [_building_line(b, result["sources"], named) for b in result["buildings"]]
    lines += [_source_line(s) for s in result["sources"]]
    if result["parameters"]["view"] != "summary":
        lines.append(f"{len(result['rows'])} of {result['total_rows']} rows are in the result table; their names are source "
                     "data, shown as data only.")
    lines += result["limitations"]
    cites = [{"ref": f"D{i + 1}", "text": f"{'TEST DATA. ' if s.get('test_data') else ''}Discovery run {s['run_id']} of source {s['source_code']} at {s['data_as_of']}; "
                                         f"status {s['discovery_status']}"}
             for i, s in enumerate(s for s in result["sources"] if s["run_id"] is not None)]
    return "\n".join(lines), result, cites
