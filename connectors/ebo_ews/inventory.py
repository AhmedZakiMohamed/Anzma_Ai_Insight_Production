"""Turns an EBO discovery result into the shared, vendor-neutral ``InventorySnapshot`` (inventory/1.0).

Blocking issues are derived from the discovery report and are counts plus fixed codes only. They are NEVER cleared:
  * every incomplete reason becomes an ``incomplete_reason`` issue (this includes TIMEOUT / History / INVALID_REFERENCE
    errors for ids that were not requested, and container timeouts that did not recover);
  * when the run is blocked, every error code seen becomes an ``error_code`` issue and every relation label an
    ``error_relation`` issue, so the 68 TIMEOUT and 24 INVALID_REFERENCE groups stay visible next to their reasons;
  * a discovery that says "incomplete" with no stated reason gets ``discovery_incomplete_unspecified``;
  * an error code or relation that is not a plain token is reported as ``unknown`` (still blocking), never dropped.
Timeouts that a single retry recovered leave no issue: that is the existing discovery rule, not changed here.
"""
from __future__ import annotations

import os
import re
import uuid
from functools import partial
from datetime import datetime, timezone
from pathlib import Path
from typing import Mapping

from connectors.sdk import (BlockingIssue, ExternalAsset, ExternalNode, ExternalPoint, InventorySnapshot, InventorySnapshotV11,
                            InventorySnapshotV12, InventoryValidationError)
from connectors.sdk.inventory_v11 import SUBORDINATE_UNAVAILABLE

from .connector import MANIFEST
from .discovery import DiscoveryReport

DEFAULT_SOURCE_CODE = "ebo-ews"
_TOKEN = re.compile(r"[A-Za-z0-9_:.-]{1,64}")


def _issues(kind: str, counter: Mapping[str, int]) -> list[BlockingIssue]:
    merged: dict[str, int] = {}
    for key, count in counter.items():
        if not isinstance(count, int) or isinstance(count, bool) or count < 1:
            continue
        code = str(key) if _TOKEN.fullmatch(str(key)) else "unknown"
        merged[code] = merged.get(code, 0) + count
    return [BlockingIssue(kind, code, count) for code, count in sorted(merged.items())]


def blocking_issues(report: DiscoveryReport, *, discovery_complete: bool) -> tuple[BlockingIssue, ...]:
    issues = _issues("incomplete_reason", report.incomplete_reasons)
    if issues or not discovery_complete:
        issues += _issues("error_code", report.error_codes) + _issues("error_relation", report.error_relations)
    if not discovery_complete and not issues:
        issues = [BlockingIssue("incomplete_reason", "discovery_incomplete_unspecified", 1)]
    return tuple(issues)


def build_snapshot(assets, points, report: DiscoveryReport, *, discovery_complete: bool,
                   source_code: str = DEFAULT_SOURCE_CODE, generated_at: str | None = None,
                   snapshot_id: str | None = None) -> InventorySnapshot:
    """Raises InventoryValidationError (no ids in the message) when the inventory breaks a contract rule."""
    issues = blocking_issues(report, discovery_complete=discovery_complete)
    return InventorySnapshot.build(
        snapshot_id=snapshot_id or str(uuid.uuid4()), source_code=source_code,
        connector_id=MANIFEST.id, connector_version=MANIFEST.version,
        generated_at=generated_at or datetime.now(timezone.utc).isoformat(),
        complete=bool(discovery_complete) and not issues, blocking_issues=issues,
        assets=tuple(assets), points=tuple(points))


def build_snapshot_v11(assets, points, report: DiscoveryReport, *, discovery_complete: bool, evidence_origin: str,
                       evidence_digest: str | None = None, subordinate_server_timeouts: int = 0,
                       source_code: str = DEFAULT_SOURCE_CODE, generated_at: str | None = None,
                       snapshot_id: str | None = None, snapshot_cls=InventorySnapshotV11) -> InventorySnapshotV11:
    """An ``inventory/1.1`` snapshot of ONE EBO server (scope is always ``local_server``: a single-server walk can never
    claim the site).

    ``subordinate_server_timeouts`` is an OPERATOR-VERIFIED count (for example the exact match reported by
    ``scripts/ebo_identity_check.py``); it is never derived here and the walk is not repeated. It ADDS the issue
    ``unavailable_reference:subordinate_server_unavailable`` and removes nothing: every 1.0 issue (TIMEOUT, relations,
    reasons) stays, so the same errors are visible under several kinds and the counts must not be summed. The category
    states what was observed, not why. The count cannot exceed the TIMEOUT errors the walk recorded.

    Coverage is conservative: ``local`` is ``complete`` only when no blocking issue exists; the site claim is
    ``incomplete`` when subordinate servers were unavailable and ``not_assessed`` otherwise."""
    if snapshot_cls is InventorySnapshotV11 and any(isinstance(a, ExternalNode) for a in assets):
        raise InventoryValidationError("raw tree nodes (folders) belong in an inventory/1.2 snapshot, not in 1.1")
    issues = list(blocking_issues(report, discovery_complete=discovery_complete))
    n = subordinate_server_timeouts
    if isinstance(n, bool) or not isinstance(n, int) or n < 0:
        raise ValueError("subordinate_server_timeouts must be a non-negative integer")
    if n:
        if n > int(report.error_codes.get("TIMEOUT", 0)):
            raise ValueError("subordinate_server_timeouts exceeds the TIMEOUT errors recorded by the walk")
        kind, code = SUBORDINATE_UNAVAILABLE
        issues.append(BlockingIssue(kind, code, n))
    complete = bool(discovery_complete) and not issues
    return snapshot_cls.build(
        snapshot_id=snapshot_id or str(uuid.uuid4()), source_code=source_code, connector_id=MANIFEST.id,
        connector_version=MANIFEST.version, generated_at=generated_at or datetime.now(timezone.utc).isoformat(),
        complete=complete, evidence_origin=evidence_origin, scope="local_server",
        local_coverage="complete" if complete else "incomplete", site_coverage="incomplete" if n else "not_assessed",
        blocking_issues=tuple(issues), assets=tuple(assets), points=tuple(points), evidence_digest=evidence_digest)


# inventory/1.2: the same snapshot, but ``assets`` are the RAW TREE (``connector.raw_nodes()``: folders and vendor types kept)
build_snapshot_v12 = partial(build_snapshot_v11, snapshot_cls=InventorySnapshotV12)


def write_snapshot(snapshot: InventorySnapshot | InventorySnapshotV11, out: Path) -> None:
    """Writes to a fresh owner-only (0600) temp file, then renames it over ``out``. A pre-existing file with looser
    permissions is replaced, not reused, so the result is always 0600."""
    import json
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f".{out.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(snapshot.to_mapping(), handle, ensure_ascii=False, indent=1)
        os.chmod(tmp, 0o600)
        os.replace(tmp, out)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
