"""Core side of inventory/1.1, 1.2 and 1.3 (negotiated by ``contract_version``): deterministic receipt validation, hashing and the promotion rule. No SQL, no I/O.

Core owns its own copy of the wire rules (it must not import ``connectors``; ``tests/contract/ingestion`` checks that this
validator and ``connectors/sdk/inventory_v11.py`` agree on shared vectors, including the content hash).

Nothing here is decided by a model: completeness, coverage and promotion are fixed rules.

inventory/1.2 is additive (docs/INGESTION_CONTRACT.md section 11.2): ``assets`` is the raw tree and each asset carries a required
boolean ``holds_points`` (inside the hash); a point may reference only a node with ``holds_points`` true. A 1.1 snapshot behaves
exactly as before (``holds_points`` stays absent, stored as NULL).

inventory/1.3 is additive over 1.2: every asset also carries the connector's labels (role, system, category, safety, number,
vendor). Core checks their shape and keeps them; it never fills one in.

Promotion rule (``promotion_decision``), in this phase:
  * a snapshot is authoritative for ``local_server`` scope only, and only when it is complete (no blocking issue at all),
    ``coverage.local == complete`` and ``scope == local_server``;
  * ``site_wide`` is NEVER promoted (decision pending; the schema cannot hold such a pointer);
  * a snapshot with ANY blocking issue (unavailable subordinate servers, unresolved History errors, caps, ...) stays
    ``observed``: its assets are stored as observed, non-authoritative data and replace nothing;
  * an older complete snapshot does not replace a newer authoritative one.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping

CONTRACT_VERSION = "inventory/1.1"
CONTRACT_VERSION_1_2 = "inventory/1.2"
CONTRACT_VERSION_1_3 = "inventory/1.3"
CONTRACT_VERSION_1_0 = "inventory/1.0"
MAX_ID_LENGTH = 128
MAX_ASSETS = 50_000
MAX_POINTS = 200_000
EVIDENCE_ORIGINS = ("lab_restored_backup", "live_customer_site")
SCOPES = ("local_server", "site_wide")
LOCAL_COVERAGE = ("complete", "incomplete")
SITE_COVERAGE = ("complete", "incomplete", "not_assessed")
SUBORDINATE_UNAVAILABLE = ("unavailable_reference", "subordinate_server_unavailable")
FORBIDDEN_METADATA_KEYS = frozenset({
    "value", "values", "current_value", "present_value", "last_value", "reading", "state", "quality",
    "timestamp", "timestamps", "time", "ts", "last_updated", "updated_at", "last_seen", "observed_at"})
FIELDS_1_1 = frozenset({
    "contract_version", "snapshot_id", "source_code", "connector_id", "connector_version", "generated_at", "complete",
    "blocking_issues", "assets", "points", "evidence_origin", "scope", "coverage", "evidence_digest", "content_hash"})
ASSET_KEYS = ("external_id", "asset_type", "name", "parent_external_id", "location", "metadata")
ASSET_KEYS_1_2 = ASSET_KEYS + ("holds_points",)
ROLES = ("building", "floor", "room", "device", "other")
CATEGORIES = ("HVAC", "NETWORKING", "ACCESS_CONTROL", "CCTV", "FIRE_ALARM")
TEXT_LABELS = ("system", "number", "vendor")
ASSET_KEYS_1_3 = ASSET_KEYS_1_2 + ("role", "category", "safety") + TEXT_LABELS
ASSET_KEYS_BY_VERSION = {CONTRACT_VERSION: ASSET_KEYS, CONTRACT_VERSION_1_2: ASSET_KEYS_1_2, CONTRACT_VERSION_1_3: ASSET_KEYS_1_3}
_SOURCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")   # = data_sources.source_code (ingest 1.0 envelope)
_CONNECTOR_ID = re.compile(r"[a-z0-9][a-z0-9._-]{1,127}")
_VERSION = re.compile(r"\d+\.\d+\.\d+")
_ISSUE_KIND = re.compile(r"[a-z][a-z0-9_]{0,31}")
_ISSUE_CODE = re.compile(r"[A-Za-z0-9_:.-]{1,64}")
_HASH = re.compile(r"sha256:[0-9a-f]{64}")
_UTC = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|\+00:00)")


class InventoryRejected(ValueError):
    """The snapshot broke a rule. ``code`` is a fixed token; the message never contains an id, a name or a value."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _bad(message: str, code: str = "SNAPSHOT_INVALID") -> None:
    raise InventoryRejected(code, message)


def _is_text(value: Any) -> bool:
    return isinstance(value, str)


def _check_id(label: str, value: Any) -> None:
    if not _is_text(value) or not value.strip():
        _bad(f"{label} must be a non-empty string")
    if len(value) > MAX_ID_LENGTH:
        _bad(f"{label} is longer than {MAX_ID_LENGTH} characters")


def _check_metadata(label: str, value: Any) -> None:
    if value is None:
        return
    if not isinstance(value, Mapping) or not all(isinstance(k, str) for k in value):
        _bad(f"{label} metadata must be an object with string keys")
    if any(k.lower() in FORBIDDEN_METADATA_KEYS for k in value):
        _bad(f"{label} metadata carries a live value or timestamp key")
    try:
        json.dumps(value, allow_nan=False)
    except (TypeError, ValueError):
        _bad(f"{label} metadata must be plain JSON data")


def _check_labels(a: Mapping[str, Any]) -> None:
    """The connector's labels are untrusted text: fixed words where we have them, short printable text elsewhere."""
    if a["role"] not in ROLES:
        _bad("asset role is not recognised")
    if a["category"] is not None and a["category"] not in CATEGORIES:
        _bad("asset category is not recognised")
    if a["safety"] is not None and not isinstance(a["safety"], bool):
        _bad("asset safety must be a boolean or null")
    for f in TEXT_LABELS:
        v = a[f]
        if v is not None and not (_is_text(v) and v.strip() and v.isprintable() and len(v) <= MAX_ID_LENGTH):
            _bad(f"asset {f} must be short printable text or null")


@dataclass(frozen=True)
class ValidSnapshot:
    snapshot_id: str
    source_code: str
    connector_id: str
    connector_version: str
    generated_at: datetime
    complete: bool
    issues: tuple[tuple[str, str, int], ...]      # (kind, code, count), sorted
    assets: tuple[dict[str, Any], ...]
    points: tuple[dict[str, Any], ...]
    evidence_origin: str
    scope: str
    local_coverage: str
    site_coverage: str
    evidence_digest: str | None
    content_hash: str
    contract_version: str = CONTRACT_VERSION


def content_hash(body: Mapping[str, Any]) -> str:
    """sha256 over canonical JSON of exactly the hashed fields (the SDK 1.1 / 1.2 / 1.3 rule, chosen by the body's contract_version):
    everything except ``content_hash``, ``snapshot_id`` and ``generated_at``; issues, assets and points are sorted."""
    version = body.get("contract_version") if body.get("contract_version") in (CONTRACT_VERSION_1_2, CONTRACT_VERSION_1_3) \
        else CONTRACT_VERSION
    asset_keys = ASSET_KEYS_BY_VERSION[version]
    hashed = {
        "contract_version": version, "source_code": body["source_code"], "connector_id": body["connector_id"],
        "connector_version": body["connector_version"], "complete": body["complete"],
        "blocking_issues": sorted(({"kind": i["kind"], "code": i["code"], "count": i["count"]}
                                   for i in body["blocking_issues"]), key=lambda i: (i["kind"], i["code"])),
        "assets": sorted(({k: a.get(k) for k in asset_keys} for a in body["assets"]),
                         key=lambda a: str(a["external_id"])),
        "points": sorted(({k: p.get(k) for k in ("external_id", "asset_external_id", "data_type", "name", "unit",
                                                  "metadata")} for p in body["points"]),
                         key=lambda p: str(p["external_id"])),
        "evidence_origin": body["evidence_origin"], "scope": body["scope"],
        "coverage": {"local": body["coverage"]["local"], "site": body["coverage"]["site"]},
        "evidence_digest": body["evidence_digest"],
    }
    raw = json.dumps(hashed, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    return "sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


def validate_snapshot(body: Any, *, source_code: str) -> ValidSnapshot:
    """Strict receipt check of an ``inventory/1.1``, ``1.2`` or ``1.3`` body for the authenticated source. Raises InventoryRejected."""
    if not isinstance(body, Mapping):
        _bad("inventory snapshot must be an object")
    version = body.get("contract_version")
    if version == CONTRACT_VERSION_1_0:
        _bad("inventory/1.0 carries no evidence_origin; upgrade it to inventory/1.1 with the stated origin",
             "ORIGIN_REQUIRED")
    if version not in (CONTRACT_VERSION, CONTRACT_VERSION_1_2, CONTRACT_VERSION_1_3):
        _bad("unsupported inventory contract_version (supported: inventory/1.1, inventory/1.2, inventory/1.3)",
             "CONTRACT_VERSION_UNSUPPORTED")
    raw_tree, asset_keys = version != CONTRACT_VERSION, ASSET_KEYS_BY_VERSION[version]
    if set(body) != FIELDS_1_1:
        _bad(f"snapshot fields mismatch; missing={sorted(FIELDS_1_1 - set(body))}, extra={sorted(set(body) - FIELDS_1_1)}")
    _check_id("snapshot_id", body["snapshot_id"])
    if not _is_text(body["source_code"]) or not _SOURCE.fullmatch(body["source_code"]):
        _bad("source_code must match the Core source code pattern")
    if body["source_code"] != source_code:   # exact: Core source codes are case-sensitive and unique as written
        _bad("snapshot source_code does not match the authenticated source", "SOURCE_MISMATCH")
    if not _is_text(body["connector_id"]) or not _CONNECTOR_ID.fullmatch(body["connector_id"]):
        _bad("connector_id must be a lowercase stable connector identifier")
    if not _is_text(body["connector_version"]) or not _VERSION.fullmatch(body["connector_version"]):
        _bad("connector_version must use MAJOR.MINOR.PATCH")
    generated = body["generated_at"]
    if not _is_text(generated) or not _UTC.fullmatch(generated):
        _bad("generated_at must be an ISO-8601 UTC timestamp")
    generated_at = datetime.fromisoformat(generated.replace("Z", "+00:00")).astimezone(timezone.utc)
    if not isinstance(body["complete"], bool):
        _bad("complete must be a boolean")
    for name in ("blocking_issues", "assets", "points"):
        if not isinstance(body[name], list) or not all(isinstance(r, Mapping) for r in body[name]):
            _bad(f"{name} must be an array of objects")
    if len(body["assets"]) > MAX_ASSETS or len(body["points"]) > MAX_POINTS:
        _bad("snapshot is larger than the accepted size", "SNAPSHOT_TOO_LARGE")

    issues: list[tuple[str, str, int]] = []
    for r in body["blocking_issues"]:
        if set(r) != {"kind", "code", "count"}:
            _bad("a blocking issue has missing or unknown fields")
        kind, code, count = r["kind"], r["code"], r["count"]
        if not _is_text(kind) or not _ISSUE_KIND.fullmatch(kind):
            _bad("blocking issue kind must be a short lowercase token")
        if not _is_text(code) or not _ISSUE_CODE.fullmatch(code):
            _bad("blocking issue code must be a short token")
        if isinstance(count, bool) or not isinstance(count, int) or count < 1:
            _bad("blocking issue count must be a positive integer")
        issues.append((kind, code, count))
    if len({(k, c) for k, c, _ in issues}) != len(issues):
        _bad("blocking issues must be unique per kind and code")
    if body["complete"] and issues:
        _bad("complete=True is not allowed while blocking issues exist")
    if not body["complete"] and not issues:
        _bad("an incomplete snapshot must say why (at least one blocking issue)")

    origin, scope, cov = body["evidence_origin"], body["scope"], body["coverage"]
    if origin not in EVIDENCE_ORIGINS:
        _bad("evidence_origin must be lab_restored_backup or live_customer_site", "ORIGIN_REQUIRED")
    if scope not in SCOPES:
        _bad("scope must be local_server or site_wide")
    if not isinstance(cov, Mapping) or set(cov) != {"local", "site"}:
        _bad("coverage must be an object with exactly 'local' and 'site'")
    local, site = cov["local"], cov["site"]
    if local not in LOCAL_COVERAGE or site not in SITE_COVERAGE:
        _bad("coverage values are not recognised")
    digest = body["evidence_digest"]
    if digest is not None and (not _is_text(digest) or not _HASH.fullmatch(digest)):
        _bad("evidence_digest must be sha256:<64 hex> or null")
    only_subordinate = {(k, c) for k, c, _ in issues} <= {SUBORDINATE_UNAVAILABLE}
    if body["complete"] and local != "complete":
        _bad("a complete snapshot must have coverage.local == complete", "COVERAGE_INCONSISTENT")
    if local == "complete" and not only_subordinate:
        _bad("coverage.local cannot be complete while other blocking issues exist", "COVERAGE_INCONSISTENT")
    if scope == "local_server" and site == "complete":
        _bad("a local_server snapshot cannot claim site coverage", "COVERAGE_INCONSISTENT")
    if site == "complete" and not (scope == "site_wide" and body["complete"] and local == "complete"):
        _bad("site coverage complete needs scope site_wide and a complete snapshot", "COVERAGE_INCONSISTENT")
    if SUBORDINATE_UNAVAILABLE in {(k, c) for k, c, _ in issues} and site == "complete":
        _bad("unavailable subordinate servers rule out a site coverage claim", "COVERAGE_INCONSISTENT")

    asset_ids: set[str] = set()
    for a in body["assets"]:
        if set(a) != set(asset_keys):
            _bad("an asset has missing or unknown fields")
        if raw_tree and not isinstance(a["holds_points"], bool):
            _bad("asset holds_points must be a boolean")
        if version == CONTRACT_VERSION_1_3:
            _check_labels(a)
        _check_id("asset external_id", a["external_id"])
        if a["external_id"] in asset_ids:
            _bad("asset ids must be unique")
        asset_ids.add(a["external_id"])
        if not _is_text(a["asset_type"]) or not a["asset_type"].strip():
            _bad("asset asset_type must be a non-empty string")
        for f in ("name", "location"):
            if a[f] is not None and not _is_text(a[f]):
                _bad(f"asset {f} must be a string")
        _check_metadata("asset", a["metadata"])
    parents: dict[str, str] = {}
    for a in body["assets"]:
        parent = a["parent_external_id"]
        if parent is None:
            continue
        _check_id("parent_external_id", parent)
        if parent == a["external_id"] or parent not in asset_ids:
            _bad("every parent must be a different listed asset")
        parents[a["external_id"]] = parent
    for start in parents:
        seen, node = {start}, parents.get(start)
        while node is not None:
            if node in seen:
                _bad("asset parent references form a cycle")
            seen.add(node)
            node = parents.get(node)
    holders = {a["external_id"] for a in body["assets"] if raw_tree and a["holds_points"]}
    point_ids: set[str] = set()
    for p in body["points"]:
        if set(p) != {"external_id", "asset_external_id", "data_type", "name", "unit", "metadata"}:
            _bad("a point has missing or unknown fields")
        _check_id("point external_id", p["external_id"])
        if p["external_id"] in point_ids:
            _bad("point ids must be unique")
        point_ids.add(p["external_id"])
        _check_id("point asset_external_id", p["asset_external_id"])
        if p["asset_external_id"] not in asset_ids:
            _bad("every point must reference a listed asset")
        if raw_tree and p["asset_external_id"] not in holders:
            _bad("a point may reference only a node with holds_points = true")
        if not _is_text(p["data_type"]) or not p["data_type"].strip():
            _bad("point data_type must be a non-empty string")
        for f in ("name", "unit"):
            if p[f] is not None and not _is_text(p[f]):
                _bad(f"point {f} must be a string")
        _check_metadata("point", p["metadata"])

    try:
        expected = content_hash(body)
    except (TypeError, ValueError):
        _bad("snapshot content is not plain JSON data")
    if body["content_hash"] != expected:
        _bad("content_hash does not match the content", "HASH_MISMATCH")
    return ValidSnapshot(
        snapshot_id=body["snapshot_id"], source_code=body["source_code"], connector_id=body["connector_id"],
        connector_version=body["connector_version"], generated_at=generated_at, complete=body["complete"],
        issues=tuple(sorted(issues)), assets=tuple(dict(a) for a in body["assets"]),
        points=tuple(dict(p) for p in body["points"]), evidence_origin=origin, scope=scope, local_coverage=local,
        site_coverage=site, evidence_digest=digest, content_hash=body["content_hash"], contract_version=version)


@dataclass(frozen=True)
class Promotion:
    authoritative: bool
    reason: str         # fixed token, stored with the snapshot


def promotion_decision(snap: ValidSnapshot, *, current_authoritative_generated_at: datetime | None) -> Promotion:
    """Deterministic. ``current_authoritative_generated_at`` is the generated_at of the snapshot the pointer for the same
    (source, origin, scope) holds now, or None."""
    if snap.scope != "local_server":
        return Promotion(False, "site_wide_promotion_not_approved")
    if snap.issues:
        return Promotion(False, "blocking_issues_present")
    if not snap.complete or snap.local_coverage != "complete":
        return Promotion(False, "not_complete")
    if current_authoritative_generated_at is not None and snap.generated_at <= current_authoritative_generated_at:
        return Promotion(False, "not_newer_than_authoritative")
    return Promotion(True, "complete_local_server")
