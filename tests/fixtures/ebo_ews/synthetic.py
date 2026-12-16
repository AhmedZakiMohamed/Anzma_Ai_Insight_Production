"""Synthetic, EBO-SHAPED test builders. No real ids, names or values; no SOAP shapes (those are unverified and never faked here).

The ids below only imitate the path-like style of EBO ids. The internal reading types are the connector's own model, not EBO's wire format.
"""
from __future__ import annotations

import copy
from datetime import datetime, timezone

from connectors.ebo_ews import mapping as m
from connectors.sdk import BlockingIssue, ExternalAsset, ExternalPoint, InventorySnapshotV11

SOURCE = "EBO-SYNTH-LAB"
BUILDING = "MAIN-TOWER"
T0 = datetime(2026, 12, 5, 10, 0, 0, tzinfo=timezone.utc)

ASSETS = [f"00/Synth/Plant/Asset{n}" for n in range(1, 8)]
# (point id, asset index, data_type, unit)
POINT_ROWS = [
    ("01/Synth/Plant/Asset1/Temp", 0, "float", "degF"),
    ("01/Synth/Plant/Asset2/Count", 1, "integer", "h"),
    ("01/Synth/Plant/Asset3/Running", 2, "boolean", None),
    ("01/Synth/Plant/Asset4/Power", 3, "float", "W"),
    ("01/Synth/Plant/Asset5/Level", 4, "float", None),
    ("01/Synth/Plant/Asset5/Label", 4, "string", None),
    ("01/Synth/Plant/Asset6/Setpoint", 5, "float", "C"),
    ("03/Synth/Plant/Asset7/Trend", 6, "float", None),
]


def snapshot(origin: str = "lab_restored_backup", source: str = SOURCE) -> InventorySnapshotV11:
    return InventorySnapshotV11.build(
        snapshot_id="00000000-0000-4000-8000-000000000001", source_code=source, connector_id="anzma.ebo-ews",
        connector_version="0.1.0", generated_at="2026-12-05T09:00:00Z", complete=False, evidence_origin=origin, scope="local_server",
        local_coverage="incomplete", site_coverage="not_assessed",
        blocking_issues=(BlockingIssue("incomplete_reason", "synthetic", 1),),
        assets=tuple(ExternalAsset(a, "synthetic") for a in ASSETS),
        points=tuple(ExternalPoint(pid, ASSETS[ai], dt, unit=u) for pid, ai, dt, u in POINT_ROWS), evidence_digest=None)


def mapping_doc(snap: InventorySnapshotV11 | None = None, origin: str = "lab_restored_backup", source: str = SOURCE) -> dict:
    snap = snap or snapshot(origin, source)
    return {
        "format": m.FORMAT, "source_code": source, "building_code": BUILDING, "origin": origin,
        "inventory_snapshot_ref": snap.content_hash,
        "points": [
            {"point_external_id": "01/Synth/Plant/Asset1/Temp", "asset_external_id": ASSETS[0], "metric_code": "temperature",
             "source_unit": "degF", "conversion": "degF_to_C", "quality_rules": {"ok": "GOOD", "stale": "UNCERTAIN", "fault": "BAD"}},
            {"point_external_id": "01/Synth/Plant/Asset4/Power", "asset_external_id": ASSETS[3], "metric_code": "power_kw",
             "source_unit": "W", "conversion": "W_to_kW", "quality_rules": {"ok": "GOOD"}}],
        "alarm_sources": [
            {"alarm_source_id": "05/Synth/Plant/Asset1/Alarm", "asset_external_id": ASSETS[0],
             "transition_map": {"raised": "hvac_fault", "cleared": "hvac_recovered"}, "severity_map": {"high": "CRITICAL", "low": "WARNING"}}],
        "review": {"status": "draft"}}


def approve(doc: dict) -> dict:
    doc = copy.deepcopy(doc)
    doc["review"] = {"status": "approved", "approved_by": m.APPROVER, "approved_at": "2026-12-05T09:30:00Z",
                     "approved_digest": m.compute_digest(doc)}
    return doc


def approved_mapping(**kw) -> m.SiteMapping:
    return m.parse_mapping(approve(mapping_doc(**kw)))
