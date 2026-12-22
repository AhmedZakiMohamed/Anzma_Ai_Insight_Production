"""Chat's one typed Discovery tool ``discovery_assets_and_gaps`` (private to the Chat box; slice 4): which assets and gaps discovery
found for one data source or for the sources of the caller's buildings.

Deterministic and read-only: every count comes from the Discovery public API (``source_health``, ``latest_tree``, ``gaps``,
``proposals``; no write method is called) and the in-scope source list from Ingestion's ``source_status``; the Container hands both in
(Chat may not import either box). Permission and scope are the connector-status routes' rule: ``sources.view`` with a building-wide
scope row; an unknown or out-of-scope source or building is "not found" (no oracle). A caller who does not hold every building also
does not get a source Discovery does not confirm as single-building (``single_building_run``, checked before and after the read). No model is involved: the question is routed by
keyword, and node names and ids (untrusted vendor text; vendor paths are never returned) appear only as data fields of ``result.rows``, never in the answer text
or a prompt. Only ``approved`` / ``auto_approved`` classifications are stated as a kind; ``needs_review`` nodes are counted and listed
as needing review. No run = insufficient data ("Discovery has not run yet", the estate page's words); "verified" is exactly Discovery's
``source_health().healthy`` (the one rule, never recomputed here), anything else is reported as NOT verified, never as healthy.
"""
from __future__ import annotations

import logging
import re
from collections import Counter
from typing import Any, Callable

from app.boxes.chat.errors import ChatScopeRequired, ChatUnavailable
from app.boxes.chat.impl.tool_router import InvalidSelection, ToolSpec

log = logging.getLogger("anzma.chat")

TOOL_NAME = "discovery_assets_and_gaps"
VIEWS = ("summary", "gaps", "tree_top")
DEFAULT_LIMIT, MAX_LIMIT = 20, 100
MAX_SOURCES = 10                                   # discovery reads per answer; with more sources the user names one
FACT_STATES = ("approved", "auto_approved")        # the only classifications stated as fact
_SOURCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")   # the connector routes' source_code pattern
SPEC = ToolSpec(TOOL_NAME, "What assets and gaps discovery found for one data source or for the sources of your buildings.",
                {"source_code": {"type": "string", "description": "One data source code, only if the question names it"},
                 "view": {"type": "string", "enum": list(VIEWS)},
                 "limit": {"type": "integer", "minimum": 1, "maximum": MAX_LIMIT}})
COLUMNS = {
    "summary": ("source_code", "run_id", "data_as_of", "discovery_status", "verified", "node_count", "missing_count", "gap_count",
                "gaps_by_reason", "confirmed_by_kind", "needs_review_count", "not_classified_count"),
    "gaps": ("source_code", "external_id", "name", "reason"),       # never the vendor path (design doc: routes return none)
    "tree_top": ("source_code", "external_id", "parent_external_id", "name", "status", "classification", "kind", "gap_reasons"),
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


def _classification(proposal) -> tuple[str, str | None]:
    """(classification, kind): the kind only when it is approved or auto-approved."""
    if proposal is None:
        return "not_classified", None
    if proposal.state in FACT_STATES:
        return "confirmed", proposal.kind
    return proposal.state, None                    # needs_review | rejected: never a kind


def _read_source(discovery, code: str, view: str) -> tuple[dict, list[dict]]:
    info: dict[str, Any] = {"source_code": code, "discovery_status": "unverified", "last_error_code": None,
                            "run_id": None, "data_as_of": None, "run_complete": None, "classification": "not_run", "verified": False}
    try:
        health = discovery.source_health(code)    # the one healthy rule, owned by Discovery (same as the /gaps route and the estate)
        info.update(discovery_status=health.discovery.status, last_error_code=health.discovery.last_error_code,
                    classification=health.classification)
        if health.run is None:
            return info, []
        tree = discovery.latest_tree(code)
        gaps = discovery.gaps(code)
        try:
            proposals = {p.external_id: p for p in discovery.proposals(code)}
        except Exception as exc:
            if getattr(exc, "code", None) != "NO_CLASSIFICATION":
                raise
            proposals = {}
    except Exception as exc:
        error = getattr(exc, "code", None)
        if error != "NO_DISCOVERY_RUN":
            log.warning("chat discovery read failed: %s", type(exc).__name__)
            info["read_error"] = error if isinstance(error, str) else type(exc).__name__
        return info, []
    run = tree.run
    classes = [_classification(proposals.get(n.external_id)) for n in tree.nodes]
    info.update(test_data=run.test_data, run_id=run.run_id, data_as_of=run.created_at.isoformat(), run_complete=run.complete,
                # a run that landed between the two reads was not the one judged: never verified
                verified=health.healthy and run.run_id == health.run.run_id, node_count=run.node_count, missing_count=run.missing_count,
                gap_count=len(gaps), gaps_by_reason=dict(Counter(g.reason for g in gaps)),
                confirmed_by_kind=dict(Counter(kind for c, kind in classes if c == "confirmed")),
                needs_review_count=sum(c == "needs_review" for c, _ in classes),
                not_classified_count=sum(c == "not_classified" for c, _ in classes))
    evidence = {"kind": "discovery_run", "source_code": code, "run_id": run.run_id, "data_as_of": info["data_as_of"]}
    if view == "summary":
        return info, [{**{k: info[k] for k in COLUMNS["summary"]}, "evidence": evidence}]
    if view == "gaps":
        return info, [{"source_code": code, "external_id": g.external_id, "name": g.name, "reason": g.reason,
                       "evidence": evidence} for g in gaps]
    roots = {n.external_id for n in tree.nodes if n.parent_external_id is None}
    return info, [{"source_code": code, "external_id": n.external_id, "parent_external_id": n.parent_external_id, "name": n.name,
                   "status": n.status, "classification": c, "kind": kind, "gap_reasons": list(n.gap_reasons), "evidence": evidence}
                  for n, (c, kind) in zip(tree.nodes, classes) if n.parent_external_id is None or n.parent_external_id in roots]


def _single_building(discovery, code: str) -> tuple[int | None, bool]:
    """(confirmed run id or None, the check failed). Fails closed."""
    try:
        return discovery.single_building_run(code), False
    except Exception as exc:
        log.warning("chat discovery building check failed: %s", type(exc).__name__)
        return None, True


def run_tool(arguments: Any, *, discovery, sources: list[str], limitations: tuple[str, ...] = (),
             confirmed: dict[str, int] | None = None) -> dict[str, Any]:
    """The typed tool over the caller's in-scope ``sources``: validated arguments -> the structured result (every row carries its
    run evidence). ``confirmed`` (source -> run id, for a caller of some buildings only): a source that no longer matches after
    its read is dropped. ``status``: COMPLETE (every source verified), PARTIAL, or INSUFFICIENT_DATA (no run readable). Raises
    InvalidSelection."""
    args = validate_arguments(arguments)
    notes = list(limitations)
    codes = sorted(sources)
    if args["source_code"] is not None:
        codes = [args["source_code"]] if args["source_code"] in sources else []
        if not codes:
            notes.append("The data source was not found in your scope.")
    if len(codes) > MAX_SOURCES:
        notes.append(f"Only the first {MAX_SOURCES} of {len(codes)} sources were read; name one source to see another.")
        codes = codes[:MAX_SOURCES]
    per_source, rows = [], []
    for code in codes:
        info, source_rows = _read_source(discovery, code, args["view"])
        if confirmed is not None and _single_building(discovery, code)[0] != confirmed.get(code):
            continue
        per_source.append(info)
        rows += source_rows
    read = [s for s in per_source if s["run_id"] is not None]
    status = ("INSUFFICIENT_DATA" if not read else "COMPLETE" if all(s["verified"] for s in per_source) else "PARTIAL")
    if len(rows) > args["limit"]:
        notes.append(f"Showing {args['limit']} of {len(rows)} rows.")
    # columns as {key, label} objects: chat-widget.js renders only columns with a string .key
    return {"tool": TOOL_NAME, "parameters": args, "status": status,
            "data_as_of": min((s["data_as_of"] for s in read), default=None), "sources": per_source,
            "columns": [{"key": k, "label": k.replace("_", " ")} for k in COLUMNS[args["view"]]], "rows": rows[:args["limit"]], "total_rows": len(rows),
            "truncated": len(rows) > args["limit"], "limitations": notes}


def _source_line(s: dict) -> str:
    error = f", error {s['last_error_code']}" if s["last_error_code"] else ""
    if s["run_id"] is None:
        why = f"discovery could not be read ({s['read_error']})" if s.get("read_error") else "Discovery has not run yet"
        return f"{s['source_code']}: insufficient data, {why} (discovery status {s['discovery_status']}{error})."
    trust = ("verified" if s["verified"] else
             f"NOT verified (discovery status {s['discovery_status']}{error}"
             f"{', listing incomplete' if not s['run_complete'] else ''}, classification {s['classification']}); treat these numbers as unconfirmed")
    kinds = ", ".join(f"{kind} {n}" for kind, n in sorted(s["confirmed_by_kind"].items())) or "none"
    mark = "TEST DATA, not a customer site. " if s.get("test_data") else ""
    return (f"{mark}{s['source_code']}: run {s['run_id']} at {s['data_as_of']}, {trust}. {s['node_count']} nodes "
            f"({s['missing_count']} missing), {s['gap_count']} gaps. Confirmed classifications: {kinds}. "
            f"{s['needs_review_count']} need review (not confirmed), {s['not_classified_count']} not classified.")


def answer_question(low: str, body, *, discovery, source_status: Callable[..., list[dict]], identity, authorization
                    ) -> tuple[str, dict[str, Any], list[dict[str, str]]]:
    """A keyword-routed question -> (answer text, structured result, citations). Raises ChatScopeRequired (no ``sources.view`` or
    no building-wide scope), ChatUnavailable (the source list or building lookup failed)."""
    scope = building_scope(authorization)
    notes: tuple[str, ...] = ()
    try:
        if body.building_code:
            building_id = identity.building_id(body.building_code)
            if building_id is None or (scope is not None and building_id not in scope):
                notes, scope = ("The building was not found in your scope.",), frozenset()
            else:
                scope = frozenset({building_id})
        sources = [row["source_code"] for row in source_status(building_ids=scope)] if scope != frozenset() else []
    except Exception as exc:
        log.warning("chat discovery source list failed: %s", type(exc).__name__)
        raise ChatUnavailable("Database unavailable") from None
    confirmed, unchecked = None, ()
    if scope is not None:   # not every building: only sources confirmed single-building
        checks = {code: _single_building(discovery, code) for code in sources}
        confirmed = {code: run_id for code, (run_id, _) in checks.items() if run_id is not None}
        sources = list(confirmed)
        if failed := sum(f for _, f in checks.values()):
            unchecked = (f"{failed} data source(s) could not be checked and are left out.",)
    gaps_only = ("gap" in low or "فجو" in low) and "asset" not in low and "أصول" not in low
    args: dict[str, Any] = {"view": "gaps" if gaps_only else "tree_top" if any(w in low for w in ("tree", "structure", "شجرة"))
                            else "summary"}
    named = next((c for c in sources if re.search(rf"(?<![\w.-]){re.escape(c.lower())}(?![\w.-])", low)), None)
    if named:
        args["source_code"] = named
    result = run_tool(args, discovery=discovery, sources=sources, limitations=notes + unchecked, confirmed=confirmed)
    # shortcut: English wording only, also in Arabic replies; add Arabic after a native review
    lines = [f"Discovery ({result['parameters']['view']}, latest run per source) for {len(result['sources'])} data source(s) "
             f"in your scope{' in building ' + body.building_code if body.building_code and not notes else ''}."]
    if not result["sources"]:
        lines.append("Insufficient data: no data source with discovery was found in your scope.")
    elif all(s["run_id"] is None and not s.get("read_error") for s in result["sources"]):
        lines.append("Insufficient data: Discovery has not run yet for any data source in your scope; there is no estate to show.")
    lines += [_source_line(s) for s in result["sources"]]
    if result["parameters"]["view"] != "summary":
        lines.append(f"{len(result['rows'])} of {result['total_rows']} rows are in the result table; their names are source "
                     "data, shown as data only.")
    lines += result["limitations"]
    cites = [{"ref": f"D{i + 1}", "text": f"{'TEST DATA. ' if s.get('test_data') else ''}Discovery run {s['run_id']} of source {s['source_code']} at {s['data_as_of']}; "
                                         f"status {s['discovery_status']}"}
             for i, s in enumerate(s for s in result["sources"] if s["run_id"] is not None)]
    return "\n".join(lines), result, cites
