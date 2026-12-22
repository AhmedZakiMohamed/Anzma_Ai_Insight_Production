"""The estate view (contract 2.2.0): what Discovery found at a site, read through the Discovery public API only. No SQL, no Core row, no
telemetry. The caller (the router) has already scoped the sources; ``all_buildings`` says whether the caller sees every building; if not, only sources
Discovery confirms as single-building are shown (``single_building_run``). Names and
vendor types are untrusted vendor text; the vendor ``path`` is never returned. ``healthy`` is Discovery's ``source_health``, not recomputed here."""
from __future__ import annotations

from collections import Counter
from dataclasses import asdict

from app.boxes.dashboards.errors import DashboardsInvalid
from app.boxes.discovery.api import DiscoveryAPI, DiscoveryError, DiscoveryState

MAX_SOURCES, MAX_LIMIT = 50, 1000
KINDS = ("building", "floor", "zone", "equipment", "point", "other")   # "other" = folder, source, unknown, unclassified
_USABLE = ("auto_approved", "approved")


def _optional(call, source):
    """A source with no classification yet is normal: None, not an error."""
    try:
        return call(source)
    except DiscoveryError as exc:
        if exc.code != "NO_CLASSIFICATION":
            raise
        return None


def _effective(proposal, current):
    """(kind, kind_source): a proposal counts only when it was made from the newest discovery run and is auto-approved or approved."""
    if proposal is None or not current:
        return "unclassified", "none"
    if proposal.state in _USABLE:
        return proposal.kind, "classified"
    return "unclassified", "needs_review" if proposal.state == "needs_review" else "rejected"


def _bucket(kind):
    return kind if kind in KINDS[:-1] else "other"


def _run(run):
    return {"run_id": run.run_id, "created_at": run.created_at, "complete": run.complete, "node_count": run.node_count,
            "missing_count": run.missing_count, "test_data": run.test_data}


def _not_found():
    return DiscoveryError(404, "SOURCE_NOT_FOUND", "The source was not found.")


def _entry(code, building_code, health, cls, run=None, counts=None):
    return {"source": code, "building_code": building_code, "healthy": health[0], "discovery": asdict(health[1]), "classification": cls[0],
            "run": run, "multi_building": cls[1], "counts": counts, "readings": "not_linked"}


def _source(discovery: DiscoveryAPI, code, building_code, confirmed):
    """One overview entry; None when a new run landed after ``confirmed`` was checked."""
    health, cls = discovery.source_health(code), _optional(discovery.latest_classification, code)
    run = counts = None
    if health.run is not None:
        tree, props = discovery.latest_tree(code), _optional(discovery.proposals, code)
        if confirmed not in (None, tree.run.run_id):
            return None
        found, current = {p.external_id: p for p in props or ()}, cls is not None and cls.run_id == tree.run.run_id
        active = [n for n in tree.nodes if n.status == "active"]
        kinds = Counter(_bucket(_effective(found.get(n.external_id), current)[0]) for n in active)
        run = _run(tree.run)
        counts = {**{k: kinds[k] for k in KINDS},
                  "lists_no_points": sum("no_data" in n.gap_reasons for n in active),
                  "unmapped_points": sum("unmapped_points" in n.gap_reasons for n in active),
                  "needs_review": None if props is None else sum(p.state == "needs_review" for p in props),
                  "missing": tree.run.missing_count}
    return _entry(code, building_code, (health.healthy, health.discovery),
                  (health.classification, bool(cls and cls.multi_building)), run, counts)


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
            entry = _entry(code, building_code, (False, DiscoveryState("unverified", None, None, None, None, error, 0)),
                           ("degraded", False))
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
    if kind is not None and kind not in KINDS:
        raise DashboardsInvalid("kind must be one of: " + ", ".join(KINDS) + ".")
    if not 1 <= limit <= MAX_LIMIT or offset < 0:
        raise DashboardsInvalid(f"limit must be 1-{MAX_LIMIT} and offset 0 or more.")
    confirmed = None
    if not all_buildings and (confirmed := discovery.single_building_run(source)) is None:
        raise _not_found()   # the same answer as an unknown or out-of-scope source, at the same order of cost
    health, cls = discovery.source_health(source), _optional(discovery.latest_classification, source)
    out = {"source": source, "state": "no_discovery", "healthy": health.healthy, "discovery": asdict(health.discovery),
           "classification_current": False, "run": None, "total": 0, "limit": limit, "offset": offset, "items": []}
    if health.run is None:   # never ran: shown as such, never as healthy
        return out
    tree, props = discovery.latest_tree(source), _optional(discovery.proposals, source)
    if confirmed not in (None, tree.run.run_id):
        raise _not_found()   # a run landed after the check
    found, current = {p.external_id: p for p in props or ()}, cls is not None and cls.run_id == tree.run.run_id
    rows = []
    for n in tree.nodes:
        p = found.get(n.external_id)
        k, k_source = _effective(p, current)
        if kind is None or _bucket(k) == kind:
            rows.append((n, p, k, k_source))
    items = [{"external_id": n.external_id, "parent_external_id": n.parent_external_id, "name": n.name, "vendor_type": n.vendor_type,
              "kind": k, "kind_source": k_source, "status": n.status, "gaps": list(n.gap_reasons),
              "lists_no_points": "no_data" in n.gap_reasons, "safety": None if p is None else p.safety,
              "proposal_current": None if p is None else current,
              "proposal_state": p.state if p is not None and current else None, "readings": "not_linked"}
             for n, p, k, k_source in rows[offset:offset + limit]]
    return {**out, "state": "ok", "classification_current": current, "run": _run(tree.run), "total": len(rows), "items": items}
