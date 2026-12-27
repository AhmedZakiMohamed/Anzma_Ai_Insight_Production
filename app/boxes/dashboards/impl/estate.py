"""The estate view (contract 3.0.0): what Discovery found at a site, read through the Discovery public API only. No SQL, no Core row, no
telemetry. The caller (the router) has already scoped the sources; ``all_buildings`` says whether the caller sees every building; if not, only sources
Discovery confirms as single-building are shown (``single_building_run``). Names and
vendor types are untrusted vendor text; the vendor ``path`` is never returned. ``healthy`` is Discovery's ``source_health``, not recomputed here."""
from __future__ import annotations

from collections import Counter
from dataclasses import asdict

from app.boxes.dashboards.errors import DashboardsInvalid
from app.boxes.discovery.api import ROLES, DiscoveryAPI, DiscoveryError, DiscoveryState, confirmed_safety

MAX_SOURCES, MAX_LIMIT = 50, 1000


def _role(node):
    """The connector's role label; unlabelled is "other". Nothing is inferred from a name or type."""
    return (node.labels or {}).get("role") or "other"


def _run(run):
    return {"run_id": run.run_id, "created_at": run.created_at, "complete": run.complete, "node_count": run.node_count,
            "missing_count": run.missing_count, "test_data": run.test_data}


def _not_found():
    return DiscoveryError(404, "SOURCE_NOT_FOUND", "The source was not found.")


def _entry(code, building_code, health, run=None, counts=None):
    return {"source": code, "building_code": building_code, "healthy": health[0], "discovery": asdict(health[1]),
            "run": run, "counts": counts, "readings": "not_linked"}


def _source(discovery: DiscoveryAPI, code, building_code, confirmed):
    """One overview entry; None when a new run landed after ``confirmed`` was checked."""
    health = discovery.source_health(code)
    run = counts = None
    if health.run is not None:
        tree = discovery.latest_tree(code)
        if confirmed not in (None, tree.run.run_id):
            return None
        active = [n for n in tree.nodes if n.status == "active"]
        roles = Counter(map(_role, active))
        run = _run(tree.run)
        counts = {**{k: roles[k] for k in ROLES},
                  "lists_no_points": sum("no_data" in n.gap_reasons for n in active),
                  "unmapped_points": sum("unmapped_points" in n.gap_reasons for n in active),
                  "missing": tree.run.missing_count}
    return _entry(code, building_code, (health.healthy, health.discovery), run, counts)


def overview(discovery: DiscoveryAPI, sources, all_buildings: bool) -> dict:
    out, truncated = [], False
    for code, building_code in sorted(sources):
        confirmed = error = None
        try:
            if not all_buildings and (confirmed := discovery.single_building_run(code)) is None:
                continue   # hidden: nothing more is read
        except DiscoveryError as exc:
            error = exc.code
        if len(out) == MAX_SOURCES:
            truncated = True   # one more visible source exists
            break
        if error is None:
            try:
                entry = _source(discovery, code, building_code, confirmed)
            except DiscoveryError as exc:
                error = exc.code
        if error is not None:   # one unreadable source never fails the summary; the fixed code only, nothing from its tree
            entry = _entry(code, building_code, (False, DiscoveryState("unverified", None, None, None, None, error, 0)))
        if entry is not None:
            out.append(entry)
    return {"state": "ok" if out else "no_sources", "truncated": truncated, "sources": out}


def tree(discovery: DiscoveryAPI, sources, all_buildings: bool) -> dict:
    """The merged tree of one building's ``sources`` (at most MAX_SOURCES). Without ``all_buildings`` only sources Discovery confirms
    single-building are merged and nothing says the others exist; one that a new run changed during the read is left out."""
    confirmed = {}
    for code in sorted(sources):
        if all_buildings or (confirmed_run := discovery.single_building_run(code)) is not None:
            confirmed[code] = None if all_buildings else confirmed_run
    codes, truncated = list(confirmed)[:MAX_SOURCES], len(confirmed) > MAX_SOURCES
    while True:
        out = discovery.site_tree(codes)
        moved = {s["source_code"] for s in out["sources"]
                 if not all_buildings and s["run_id"] is not None and s["run_id"] != confirmed[s["source_code"]]}
        if not moved:
            break
        codes = [c for c in codes if c not in moved]   # ends: the list only shrinks
    for s in out["sources"]:
        s["healthy"] = discovery.source_health(s["source_code"]).healthy   # a failed discovery never looks healthy
    return {"state": "ok" if codes else "no_sources", "truncated": truncated, **out}


def nodes(discovery: DiscoveryAPI, source: str, kind, limit: int, offset: int, all_buildings: bool) -> dict:
    if kind is not None and kind not in ROLES:
        raise DashboardsInvalid("kind must be one of: " + ", ".join(ROLES) + ".")
    if not 1 <= limit <= MAX_LIMIT or offset < 0:
        raise DashboardsInvalid(f"limit must be 1-{MAX_LIMIT} and offset 0 or more.")
    confirmed = None
    if not all_buildings and (confirmed := discovery.single_building_run(source)) is None:
        raise _not_found()   # the same answer as an unknown or out-of-scope source, at the same order of cost
    health = discovery.source_health(source)
    out = {"source": source, "state": "no_discovery", "healthy": health.healthy, "discovery": asdict(health.discovery),
           "run": None, "total": 0, "limit": limit, "offset": offset, "items": []}
    if health.run is None:   # never ran: shown as such, never as healthy
        return out
    tree = discovery.latest_tree(source)
    if confirmed not in (None, tree.run.run_id):
        raise _not_found()   # a run landed after the check
    rows = [n for n in tree.nodes if kind is None or _role(n) == kind]
    checked = confirmed_safety(discovery, source, tree.run.run_id, tree.nodes)
    items = [{"external_id": n.external_id, "parent_external_id": n.parent_external_id, "name": n.name, "vendor_type": n.vendor_type,
              "kind": _role(n), "status": n.status, "gaps": list(n.gap_reasons), "lists_no_points": "no_data" in n.gap_reasons,
              "safety": (n.labels or {}).get("safety"), "safety_confirmed": n.external_id in checked, "readings": "not_linked"}
             for n in rows[offset:offset + limit]]
    return {**out, "state": "ok", "run": _run(tree.run), "total": len(rows), "items": items}
