"""Classification run, proposal list and the approve/reject step. Each function runs on the box's open session (connection, cursor).

Discovery only PROPOSES: nothing here writes Core assets, buildings or mappings. A decision records who made it (``decided_by`` is
the caller's authenticated user id; the box applies no permission, the route policy comes with slice 4) and writes one durable audit row.
"""
from __future__ import annotations

from typing import Any

from app.boxes.db import api as db_api
from app.boxes.discovery.errors import DiscoveryError
from app.boxes.discovery.impl import classify, engine
from app.boxes.discovery.impl.classify import AUTO, REVIEW
from app.boxes.discovery.types import (PROPOSAL_STATES, AssetCandidate, ClassificationRun, Proposal, RawNode)

MAX_USER_ID = 2**63 - 1    # BIGINT
KEEP_CLASS_RUNS = 20     # classification runs kept per source (owner decision); nodes are never deleted


def _ready(cur) -> None:
    if not db_api.discovery_class_schema_ready(cur):
        raise DiscoveryError(503, "DISCOVERY_SCHEMA_NOT_APPLIED", "Apply database migration 029 before using classification.")


def _proposal(row: dict[str, Any]) -> Proposal:
    return Proposal(row["proposal_id"], row["external_id"], row["kind"], row["confidence"], row["reason"], row["state"], row["safety"],
                    tuple(AssetCandidate(c["asset_id"], c["score"]) for c in row["asset_candidates"]),
                    tuple(row["metric_suggestions"]), row["decided_by"], row["decided_at"])


def _class_run(source_code: str, row: dict[str, Any]) -> ClassificationRun:
    return ClassificationRun(row["class_run_id"], row["run_id"], source_code, row["created_at"], row["building_id"], row["multi_building"],
                             row["node_count"], row["auto_approved_count"], row["needs_review_count"], row["test_data"])


def classify_latest(conn, cur, source_id: int, source_code: str, seen: bool | None = None) -> ClassificationRun:
    _ready(cur)
    db_api.lock_discovery_source(cur, source_id)
    runs = db_api.recent_discovery_runs(cur, source_id, 1, seen)
    if not runs:
        raise DiscoveryError(404, "NO_DISCOVERY_RUN", "The source has no discovery run yet.")
    nodes = [RawNode(r["external_id"], r["parent_external_id"], r["vendor_type"], r["name"], r["path"], r["point_count"], r["listing_complete"])
             for r in db_api.discovery_raw_nodes(cur, runs[0]["run_id"])]
    building_id = db_api.source_building_id(cur, source_id)
    assets = db_api.building_assets(cur, building_id)
    if len(assets) >= db_api.MAX_BUILDING_ASSETS:
        raise DiscoveryError(422, "TOO_MANY_ASSETS", "The building has too many assets to match.")
    rows, multi = classify.classify_nodes(nodes, assets)
    # A building the source stopped listing stays in the tree as missing and is still shown, so it still counts (fail closed).
    gone = [r for r in db_api.discovery_tree_nodes(cur, runs[0]["run_id"]) if r["status"] == engine.STATUS_MISSING]
    lost = sum(classify.classify_node(RawNode(r["external_id"], r["parent_external_id"], r["vendor_type"], r["name"], r["path"],
                                              r["point_count"], True), True)[0] == "building" for r in gone)
    multi = multi or sum(r["kind"] == "building" for r in rows) + lost > 1
    previous = db_api.latest_class_run(cur, source_id, runs[0]["test_data"])   # read before insert; never a decision made on the other kind of data
    if previous:   # carry an earlier decision over only when the node's kind is unchanged; a changed kind goes back to review
        kept = {d["external_id"]: d for d in db_api.decided_proposals(cur, previous["class_run_id"])}
        for r in rows:
            d = kept.get(r["external_id"])
            if d and d["kind"] == r["kind"] and r["state"] == REVIEW:
                r.update(state=d["state"], decided_by=d["decided_by"], decided_at=d["decided_at"])
    counts = {"nodes": len(rows), "auto_approved": sum(r["state"] == AUTO for r in rows), "needs_review": sum(r["state"] == REVIEW for r in rows)}
    made = db_api.insert_class_run(cur, source_id, runs[0]["run_id"], building_id, multi, counts)
    db_api.insert_proposals(cur, made["class_run_id"], rows)
    entry = engine.audit_entry(runs[0]["run_id"], {**counts, "safety": sum(r["safety"] for r in rows)})
    safety_auto = any(r["safety"] and r["state"] == AUTO for r in rows)   # a distinct line, so safety items no person checked can be listed
    message = engine.AUDIT_MESSAGE + " (safety item)" if safety_auto else engine.AUDIT_MESSAGE if counts["auto_approved"] else "classified by discovery"
    db_api.insert_discovery_audit(cur, runs[0]["run_id"], {**entry, "action": "classified", "message": message})
    db_api.prune_class_runs(cur, source_id, KEEP_CLASS_RUNS, runs[0]["test_data"])   # test runs never push out live decisions
    conn.commit()
    engine.logger.info("%s: classified run=%s nodes=%s auto_approved=%s needs_review=%s", message, runs[0]["run_id"],
                       counts["nodes"], counts["auto_approved"], counts["needs_review"])
    return ClassificationRun(made["class_run_id"], runs[0]["run_id"], source_code, made["created_at"], building_id, multi,
                             counts["nodes"], counts["auto_approved"], counts["needs_review"], runs[0]["test_data"])


def latest_classification(cur, source_id: int, source_code: str, seen: bool | None = None) -> ClassificationRun:
    _ready(cur)
    latest = db_api.latest_class_run(cur, source_id, seen)
    if latest is None:
        raise DiscoveryError(404, "NO_CLASSIFICATION", "The source has no classification yet.")
    return _class_run(source_code, latest)


def list_proposals(cur, source_id: int, state: str | None, seen: bool | None = None) -> list[Proposal]:
    if state is not None and state not in PROPOSAL_STATES:
        raise DiscoveryError(422, "STATE_INVALID", "state must be one of: " + ", ".join(PROPOSAL_STATES) + ".")
    _ready(cur)
    latest = db_api.latest_class_run(cur, source_id, seen)
    if latest is None:
        raise DiscoveryError(404, "NO_CLASSIFICATION", "The source has no classification yet.")
    return [_proposal(r) for r in db_api.class_proposals(cur, latest["class_run_id"], state)]


def decide(conn, cur, proposal_id: int, approve: bool, decided_by: int, seen: bool | None = None) -> Proposal:
    if not isinstance(approve, bool):
        raise DiscoveryError(422, "DECISION_INVALID", "approve must be true or false.")
    if not isinstance(decided_by, int) or isinstance(decided_by, bool) or not 1 <= decided_by <= MAX_USER_ID:
        raise DiscoveryError(422, "DECIDED_BY_INVALID", "decided_by must be a user id (a whole number, 1 or more).")
    _ready(cur)
    ok_id = isinstance(proposal_id, int) and not isinstance(proposal_id, bool) and proposal_id > 0
    source_id = db_api.proposal_source_id(cur, proposal_id) if ok_id else None
    if source_id is not None:
        # Same order as classify_latest (source lock first, then the row): a classification reads the earlier decisions under this lock, so a
        # decision is either committed before it reads or waits for it; and no lock-order deadlock with its retention delete.
        db_api.lock_discovery_source(cur, source_id)
    found = db_api.lock_proposal(cur, proposal_id) if source_id is not None else None   # re-read under both locks: state may have changed
    if found is None:
        raise DiscoveryError(404, "PROPOSAL_NOT_FOUND", "The proposal was not found.")
    latest = db_api.latest_class_run(cur, source_id, seen)   # a classification that finished after the caller listed the proposals replaced this one
    if latest is None or latest["class_run_id"] != found["class_run_id"]:
        raise DiscoveryError(409, "PROPOSAL_NOT_CURRENT", "The proposal is not part of the latest classification of this source.")
    if found["state"] != REVIEW:
        raise DiscoveryError(409, "PROPOSAL_NOT_REVIEWABLE", "Only a proposal that needs review can be decided.")
    state = "approved" if approve else "rejected"
    row = db_api.set_proposal_state(cur, proposal_id, state, decided_by)
    if not row:   # another decision won between the read and the update
        raise DiscoveryError(409, "PROPOSAL_NOT_REVIEWABLE", "Only a proposal that needs review can be decided.")
    # external_id is the vendor's opaque node id, not a name or path; it (with class_run_id) keeps the row meaningful after the proposal is
    # deleted by retention.
    db_api.insert_discovery_audit(cur, found["run_id"], {"actor": f"user:{decided_by}", "action": f"proposal_{state}", "message": f"{state} by user",
                                                         "counts": {"proposal_id": proposal_id, "user_id": decided_by,
                                                                    "class_run_id": found["class_run_id"], "external_id": found["external_id"],
                                                                    "safety": found["safety"]}})
    conn.commit()
    return _proposal(row)
