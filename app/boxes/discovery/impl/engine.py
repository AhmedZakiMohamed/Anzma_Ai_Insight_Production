"""The Discovery engine: pure functions, no database, no I/O. Raw nodes in, a logical tree, a run diff, gaps and the audit
record out. Nothing here knows a vendor; slice 1 classifies nothing (every kind is ``unclassified``)."""
from __future__ import annotations

import logging
from dataclasses import replace
from typing import Any, Collection, Mapping, Sequence

from app.boxes.discovery.errors import DiscoveryError
from app.boxes.discovery.types import (GAP_REASONS, KIND_SOURCE, KIND_UNCLASSIFIED, LABELS, MAX_ID_LENGTH, MAX_LABEL_LENGTH, MAX_NODES,
                                       MAX_TEXT_LENGTH, ROLES, STATUS_ACTIVE, STATUS_MISSING, Gap, RawNode, RunDiff, TreeNode)

logger = logging.getLogger("anzma.discovery")
AUDIT_MESSAGE = "auto-approved by discovery"


def _invalid(message: str) -> DiscoveryError:
    return DiscoveryError(422, "NODES_INVALID", message)   # messages never carry an id, name or path


def _good_labels(labels: Any) -> bool:
    return (isinstance(labels, Mapping) and set(labels) <= set(LABELS) and labels.get("role") in ROLES
            and labels.get("safety") in (None, True, False)
            and all(v is None or isinstance(v, str) and len(v) <= MAX_LABEL_LENGTH
                    for v in (labels.get(k) for k in ("system", "category", "number", "vendor"))))


def validate_nodes(nodes: Sequence[RawNode]) -> None:
    """Trust boundary: refuse (never cut or repair) a bad listing."""
    if len(nodes) > MAX_NODES:
        raise DiscoveryError(422, "TOO_MANY_NODES", f"A run takes at most {MAX_NODES} nodes.")
    seen: set[str] = set()
    for n in nodes:
        if not isinstance(n, RawNode):
            raise _invalid("Every node must be a RawNode.")
        if not isinstance(n.external_id, str) or not 1 <= len(n.external_id) <= MAX_ID_LENGTH:
            raise _invalid(f"external_id must be 1-{MAX_ID_LENGTH} characters.")
        if n.external_id in seen:
            raise _invalid("external_id must be unique within a run.")
        seen.add(n.external_id)
        if n.parent_external_id is not None and (not isinstance(n.parent_external_id, str)
                                                 or not 1 <= len(n.parent_external_id) <= MAX_ID_LENGTH):
            raise _invalid(f"parent_external_id must be null or 1-{MAX_ID_LENGTH} characters.")
        if not isinstance(n.vendor_type, str) or not 1 <= len(n.vendor_type) <= MAX_TEXT_LENGTH:
            raise _invalid("vendor_type must be a non-empty string.")
        for text in (n.name, n.path):
            if text is not None and (not isinstance(text, str) or len(text) > MAX_TEXT_LENGTH):
                raise _invalid(f"name and path must be null or at most {MAX_TEXT_LENGTH} characters.")
        if not isinstance(n.point_count, int) or isinstance(n.point_count, bool) or n.point_count < 0:
            raise _invalid("point_count must be a whole number, 0 or more.")
        if n.labels is not None and not _good_labels(n.labels):
            raise _invalid("labels must be null or a role with its known, bounded labels.")


def _cut_cycles(parent: dict[str, str | None]) -> set[str]:
    """Detach one node per cycle (the smallest external_id, so the result does not depend on input order). Iterative."""
    cut: set[str] = set()
    state: dict[str, int] = {}          # 1 = on the current walk, 2 = finished
    for start in sorted(parent):
        if start in state:
            continue
        path, cur = [], start
        while cur is not None and cur not in state:
            state[cur] = 1
            path.append(cur)
            cur = parent[cur]
        if cur is not None and state[cur] == 1:
            victim = min(path[path.index(cur):])
            parent[victim] = None
            cut.add(victim)
        for p in path:
            state[p] = 2
    return cut


def build_tree(nodes: Sequence[RawNode], unmapped_points: Mapping[str, int] | None = None) -> list[TreeNode]:
    """One TreeNode per raw node, sorted by external_id. ``unmapped_points``: external_id -> points whose device has no Core
    mapping (omit it when mapping is unknown: no unmapped_points gap is then reported)."""
    known = {n.external_id for n in nodes}
    orphans = {n.external_id for n in nodes if n.parent_external_id is not None and n.parent_external_id not in known}
    parent = {n.external_id: n.parent_external_id if n.parent_external_id in known else None for n in nodes}
    cycles = _cut_cycles(parent)
    unmapped = unmapped_points or {}
    out = []
    for n in sorted(nodes, key=lambda x: x.external_id):
        i = n.external_id
        reasons = {"orphan_parent_missing": i in orphans, "parent_cycle": i in cycles,
                   "discovery_incomplete": not n.listing_complete,
                   "no_data": n.listing_complete and n.point_count == 0,     # a partial listing proves nothing about "no data"
                   "unmapped_points": unmapped.get(i, 0) > 0}
        gaps = tuple(r for r in GAP_REASONS if reasons[r])
        out.append(TreeNode(i, parent[i], KIND_UNCLASSIFIED, 0.0, STATUS_ACTIVE, gaps, n.vendor_type, n.name, n.path,
                            n.point_count, n.labels))
    return out


def logical_view(source_code: str, tree: Sequence[TreeNode]) -> list[TreeNode]:
    """The system view: every node of ``tree`` kept once, plus a derived source node on top. A stated parent is kept; a root hangs under
    the source (membership); a node whose parent is missing or whose cycle was cut has no trustworthy link and hangs under a derived
    ``unlinked`` group (present only when used). No link is invented. Design: section "Automatic classification and the two views"."""
    taken = {n.external_id for n in tree}
    ids = []
    for stem in ("source:", "unlinked:"):
        i = stem + source_code
        while i in taken:
            i = "~" + i       # never clash with a vendor id
        ids.append(i)
    src, loose = ids
    out = [replace(n, parent_external_id=n.parent_external_id if n.parent_external_id is not None
                   else loose if {"orphan_parent_missing", "parent_cycle"} & set(n.gap_reasons) else src) for n in tree]
    extra = [TreeNode(loose, src, "folder", 1.0, STATUS_ACTIVE, (), "unlinked", "unlinked", None, 0)] if any(
        n.parent_external_id == loose for n in out) else []
    return [TreeNode(src, None, KIND_SOURCE, 1.0, STATUS_ACTIVE, (), "source", source_code, None, 0), *extra, *out]


def _fingerprint(n: RawNode) -> tuple:
    return (n.parent_external_id, n.vendor_type, n.name, n.path, n.point_count, n.labels)


def diff_nodes(before: Sequence[RawNode], after: Sequence[RawNode], previously_missing: Collection[str] = ()) -> RunDiff:
    """``previously_missing``: ids that were marked missing in the earlier run; one listed again is ``returned``, not ``new``."""
    a, b, gone = {n.external_id: n for n in before}, {n.external_id: n for n in after}, set(previously_missing)
    return RunDiff(new=tuple(sorted(b.keys() - a.keys() - gone)),
                   changed=tuple(sorted(i for i in a.keys() & b.keys() if _fingerprint(a[i]) != _fingerprint(b[i]))),
                   missing=tuple(sorted(a.keys() - b.keys())), returned=tuple(sorted(b.keys() & gone - a.keys())))


def keep_unlisted(nodes: Sequence[RawNode], before: Sequence[RawNode]) -> list[RawNode]:
    """For a partial listing, which proves nothing about removal: the nodes plus every node of ``before`` it does not list, kept
    as not completely listed. ``before`` holds no missing node, so a missing one stays missing."""
    listed = {n.external_id for n in nodes}
    return [*nodes, *(replace(n, listing_complete=False) for n in before if n.external_id not in listed)]


def carry_missing(current: Sequence[TreeNode], previous: Sequence[TreeNode]) -> list[TreeNode]:
    """The current tree plus every earlier node it no longer lists, kept as-is and marked ``missing`` (never deleted)."""
    present = {n.external_id for n in current}
    kept = [TreeNode(n.external_id, n.parent_external_id, n.kind, n.confidence, STATUS_MISSING, (), n.vendor_type,
                     n.name, n.path, n.point_count, n.labels) for n in previous if n.external_id not in present]
    return sorted([*current, *kept], key=lambda x: x.external_id)


def gap_list(tree: Sequence[TreeNode]) -> list[Gap]:
    """One Gap per (active node, reason), by external_id then reason order. Missing nodes are reported by status and diff, not here."""
    return [Gap(n.external_id, n.name, n.path, reason) for n in sorted(tree, key=lambda x: x.external_id)
            if n.status == STATUS_ACTIVE for reason in n.gap_reasons]


def run_counts(tree: Sequence[TreeNode], diff: RunDiff, *, complete: bool) -> dict[str, Any]:
    return {"nodes": sum(n.status == STATUS_ACTIVE for n in tree), "new": len(diff.new), "changed": len(diff.changed),
            "returned": len(diff.returned), "missing": sum(n.status == STATUS_MISSING for n in tree), "gaps": len(gap_list(tree)), "complete": complete}


def audit_entry(run_id: int, counts: Mapping[str, Any]) -> dict[str, Any]:
    """The audit record of one run: who approved, which run, how many. Counts only, no id, name or path."""
    return {"action": "auto_approved", "actor": "discovery", "message": AUDIT_MESSAGE, "run_id": run_id, "counts": dict(counts)}


def log_run(run_id: int, counts: Mapping[str, Any]) -> None:
    logger.info("%s: run=%s nodes=%s new=%s returned=%s changed=%s missing=%s gaps=%s complete=%s", AUDIT_MESSAGE, run_id, counts["nodes"],
                counts["new"], counts["returned"], counts["changed"], counts["missing"], counts["gaps"], counts["complete"])
