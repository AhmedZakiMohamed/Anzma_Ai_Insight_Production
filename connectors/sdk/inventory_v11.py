"""inventory/1.1: an ADDITIVE version of the inventory snapshot. ``inventory/1.0`` (``inventory.py``) is unchanged and
still readable; this module adds the fields Core needs to keep coverage claims apart.

New semantic fields (all inside ``content_hash``):
  * ``evidence_origin``  required: ``lab_restored_backup`` or ``live_customer_site``. Never inferred, never defaulted.
  * ``scope``            what the walk covered: ``local_server`` (one server) or ``site_wide``.
  * ``coverage``         ``{"local": complete|incomplete, "site": complete|incomplete|not_assessed}``.
  * ``evidence_digest``  optional ``sha256:<64 hex>`` of a LOCAL evidence file. Names and ids stay in that file; a
                         snapshot carries only the digest.

Rules enforced on construction (``InventoryValidationError``; messages never contain an id or a name). All the 1.0 rules
hold (ids, parents, points, complete <-> blocking issues, hash), plus:
  * ``complete=True`` needs ``coverage.local == complete`` and no blocking issues; ``complete`` keeps its 1.0 meaning
    (no blocking issue at all, so it never means "site-wide");
  * ``coverage.local == complete`` is allowed only when every blocking issue is ``subordinate_server_unavailable``;
    any other issue (caps, container errors, INVALID_REFERENCE, ...) forces ``local == incomplete``;
  * ``coverage.site == complete`` needs ``scope == site_wide``, ``complete=True`` and ``local == complete``; a
    ``local_server`` snapshot can never claim site coverage, and a snapshot with ``subordinate_server_unavailable``
    issues can never claim it either.
``subordinate_server_unavailable`` (kind ``unavailable_reference``) is an attributable category for a referenced
subordinate server that did not answer. It is ALWAYS a blocking issue. It says what was observed, not why.

Hashed content: the 1.0 object (with ``contract_version`` = ``inventory/1.1``) plus ``evidence_origin``, ``scope``,
``coverage`` and ``evidence_digest``. NOT hashed: ``content_hash``, ``snapshot_id``, ``generated_at`` (as in 1.0).

Version handling: ``parse_inventory_snapshot`` reads either version by ``contract_version``; an unknown version is an
error. ``upgrade_to_1_1`` turns a 1.0 snapshot into 1.1 only when the caller states the evidence origin (1.0 has none).
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, fields
from typing import Any, ClassVar, Mapping

from .contracts import ExternalAsset, ExternalPoint, _require_utc
from .inventory import (CONTRACT_VERSION as CONTRACT_VERSION_1_0, MAX_ID_LENGTH, BlockingIssue, InventorySnapshot,
                        InventoryValidationError, _asset_mapping, _fail, _point_mapping, _CONNECTOR_ID, _HASH, _SOURCE,
                        _VERSION, _check_id)

# Same pattern as Core's data_sources.source_code (ingest 1.0 envelope); 1.0's lowercase-only pattern would make a Core source
# such as "EBO-P5000" impossible to name.
_SOURCE_CODE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")

CONTRACT_VERSION = "inventory/1.1"
EVIDENCE_ORIGINS = ("lab_restored_backup", "live_customer_site")
SCOPES = ("local_server", "site_wide")
LOCAL_COVERAGE = ("complete", "incomplete")
SITE_COVERAGE = ("complete", "incomplete", "not_assessed")
SUBORDINATE_UNAVAILABLE = ("unavailable_reference", "subordinate_server_unavailable")  # (kind, code)
_EXTRA_FIELDS = ("evidence_origin", "scope", "coverage", "evidence_digest")


def _coverage_tuple(value: Any) -> tuple[str, str]:
    if not isinstance(value, Mapping) or set(value) != {"local", "site"}:
        _fail("coverage must be an object with exactly 'local' and 'site'")
    return value["local"], value["site"]


def check_coverage_rules(*, complete: bool, issues: tuple[BlockingIssue, ...], evidence_origin: Any, scope: Any,
                         local: Any, site: Any, evidence_digest: Any) -> None:
    """The deterministic 1.1 rules. Core repeats them on receipt; this function is the producer-side copy."""
    if evidence_origin not in EVIDENCE_ORIGINS:
        _fail(f"evidence_origin must be one of {EVIDENCE_ORIGINS}")
    if scope not in SCOPES:
        _fail(f"scope must be one of {SCOPES}")
    if local not in LOCAL_COVERAGE:
        _fail(f"coverage.local must be one of {LOCAL_COVERAGE}")
    if site not in SITE_COVERAGE:
        _fail(f"coverage.site must be one of {SITE_COVERAGE}")
    if evidence_digest is not None and (not isinstance(evidence_digest, str) or not _HASH.fullmatch(evidence_digest)):
        _fail("evidence_digest must be sha256:<64 hex> or null")
    kinds = {(i.kind, i.code) for i in issues}
    only_subordinate = kinds <= {SUBORDINATE_UNAVAILABLE}
    if complete and local != "complete":
        _fail("a complete snapshot must have coverage.local == complete")
    if local == "complete" and not only_subordinate:
        _fail("coverage.local cannot be complete while blocking issues other than subordinate_server_unavailable exist")
    if scope == "local_server" and site == "complete":
        _fail("a local_server snapshot cannot claim site coverage")
    if site == "complete" and not (scope == "site_wide" and complete and local == "complete"):
        _fail("coverage.site == complete needs scope site_wide, complete=True and coverage.local == complete")
    if SUBORDINATE_UNAVAILABLE in kinds and site == "complete":
        _fail("unavailable subordinate servers rule out a site coverage claim")


def compute_content_hash(*, source_code: str, connector_id: str, connector_version: str, complete: bool,
                         blocking_issues: tuple[BlockingIssue, ...], assets: tuple[ExternalAsset, ...],
                         points: tuple[ExternalPoint, ...], evidence_origin: str, scope: str, local: str, site: str,
                         evidence_digest: str | None, contract_version: str = CONTRACT_VERSION,
                         asset_map=_asset_mapping) -> str:
    # contract_version and asset_map are the two hooks inventory/1.2 uses; the defaults hash exactly as 1.1 always did
    body = {
        "contract_version": contract_version, "source_code": source_code, "connector_id": connector_id,
        "connector_version": connector_version, "complete": complete,
        "blocking_issues": [i.to_mapping() for i in sorted(blocking_issues, key=lambda i: (i.kind, i.code))],
        "assets": [asset_map(a) for a in sorted(assets, key=lambda a: str(a.external_id))],
        "points": [_point_mapping(p) for p in sorted(points, key=lambda p: str(p.external_id))],
        "evidence_origin": evidence_origin, "scope": scope,
        "coverage": {"local": local, "site": site}, "evidence_digest": evidence_digest,
    }
    try:
        raw = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    except (TypeError, ValueError):
        raise InventoryValidationError("snapshot content is not plain JSON data") from None
    return "sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class InventorySnapshotV11:
    contract_version: str
    snapshot_id: str
    source_code: str
    connector_id: str
    connector_version: str
    generated_at: str
    complete: bool
    blocking_issues: tuple[BlockingIssue, ...]
    assets: tuple[ExternalAsset, ...]
    points: tuple[ExternalPoint, ...]
    evidence_origin: str
    scope: str
    coverage: Mapping[str, str]
    evidence_digest: str | None
    content_hash: str
    # hooks for inventory/1.2 (inventory_v12.py), which differs only in these four things
    _LABEL: ClassVar[str] = CONTRACT_VERSION
    _asset_cls: ClassVar[type] = ExternalAsset
    _asset_map = staticmethod(_asset_mapping)
    _hash = staticmethod(compute_content_hash)

    def __post_init__(self) -> None:
        if self.contract_version != self._LABEL:
            _fail(f"contract_version must be {self._LABEL}")
        _check_id("snapshot_id", self.snapshot_id)
        if not isinstance(self.source_code, str) or not _SOURCE_CODE.fullmatch(self.source_code):
            _fail("source_code must match the Core source code pattern")
        if not isinstance(self.connector_id, str) or not _CONNECTOR_ID.fullmatch(self.connector_id):
            _fail("connector_id must be a lowercase stable connector identifier")
        if not isinstance(self.connector_version, str) or not _VERSION.fullmatch(self.connector_version):
            _fail("connector_version must use MAJOR.MINOR.PATCH")
        try:
            _require_utc(self.generated_at, "generated_at")
        except ValueError as exc:
            _fail(str(exc))
        if not isinstance(self.complete, bool):
            _fail("complete must be a boolean")
        for name in ("blocking_issues", "assets", "points"):
            if not isinstance(getattr(self, name), tuple):
                _fail(f"{name} must be a tuple")
        if not all(isinstance(i, BlockingIssue) for i in self.blocking_issues):
            _fail("blocking_issues must contain BlockingIssue records")
        if self.complete and self.blocking_issues:
            _fail("complete=True is not allowed while blocking issues exist")
        if not self.complete and not self.blocking_issues:
            _fail("an incomplete snapshot must say why (at least one blocking issue)")
        if len({(i.kind, i.code) for i in self.blocking_issues}) != len(self.blocking_issues):
            _fail("blocking issues must be unique per kind and code")
        local, site = _coverage_tuple(self.coverage)
        check_coverage_rules(complete=self.complete, issues=self.blocking_issues, evidence_origin=self.evidence_origin,
                             scope=self.scope, local=local, site=site, evidence_digest=self.evidence_digest)
        InventorySnapshot._check_assets(self)   # same asset / point rules as 1.0 (they read only self.assets / .points)
        InventorySnapshot._check_points(self)
        if not isinstance(self.content_hash, str) or not _HASH.fullmatch(self.content_hash):
            _fail("content_hash must be sha256:<64 hex>")
        if self.content_hash != self.expected_hash():
            _fail("content_hash does not match the content (snapshot was altered or built incorrectly)")

    def expected_hash(self) -> str:
        local, site = _coverage_tuple(self.coverage)
        return self._hash(
            source_code=self.source_code, connector_id=self.connector_id, connector_version=self.connector_version,
            complete=self.complete, blocking_issues=self.blocking_issues, assets=self.assets, points=self.points,
            evidence_origin=self.evidence_origin, scope=self.scope, local=local, site=site,
            evidence_digest=self.evidence_digest)

    @classmethod
    def build(cls, *, snapshot_id: str, source_code: str, connector_id: str, connector_version: str,
              generated_at: str, complete: bool, evidence_origin: str, scope: str, local_coverage: str,
              site_coverage: str, blocking_issues: tuple[BlockingIssue, ...] = (),
              assets: tuple[ExternalAsset, ...] = (), points: tuple[ExternalPoint, ...] = (),
              evidence_digest: str | None = None) -> "InventorySnapshotV11":
        if not isinstance(blocking_issues, tuple) or not all(isinstance(i, BlockingIssue) for i in blocking_issues):
            _fail("blocking_issues must be a tuple of BlockingIssue records")
        if not isinstance(assets, tuple) or not isinstance(points, tuple):
            _fail("assets and points must be tuples")
        if not all(isinstance(a, ExternalAsset) for a in assets) or not all(isinstance(p, ExternalPoint) for p in points):
            _fail("assets and points must contain ExternalAsset / ExternalPoint records")
        issues = tuple(sorted(blocking_issues, key=lambda i: (i.kind, i.code)))
        assets = tuple(sorted(assets, key=lambda a: str(a.external_id)))
        points = tuple(sorted(points, key=lambda p: str(p.external_id)))
        # validate the coverage words first so the hash is never computed over an invalid value
        check_coverage_rules(complete=complete, issues=issues, evidence_origin=evidence_origin, scope=scope,
                             local=local_coverage, site=site_coverage, evidence_digest=evidence_digest)
        digest = cls._hash(
            source_code=source_code, connector_id=connector_id, connector_version=connector_version,
            complete=complete, blocking_issues=issues, assets=assets, points=points, evidence_origin=evidence_origin,
            scope=scope, local=local_coverage, site=site_coverage, evidence_digest=evidence_digest)
        return cls(cls._LABEL, snapshot_id, source_code, connector_id, connector_version, generated_at, complete,
                   issues, assets, points, evidence_origin, scope, {"local": local_coverage, "site": site_coverage},
                   evidence_digest, digest)

    def to_mapping(self) -> dict[str, Any]:
        return {"contract_version": self.contract_version, "snapshot_id": self.snapshot_id,
                "source_code": self.source_code, "connector_id": self.connector_id,
                "connector_version": self.connector_version, "generated_at": self.generated_at,
                "complete": self.complete, "blocking_issues": [i.to_mapping() for i in self.blocking_issues],
                "assets": [self._asset_map(a) for a in self.assets], "points": [_point_mapping(p) for p in self.points],
                "evidence_origin": self.evidence_origin, "scope": self.scope, "coverage": dict(self.coverage),
                "evidence_digest": self.evidence_digest, "content_hash": self.content_hash}

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "InventorySnapshotV11":
        if not isinstance(value, Mapping):
            _fail("inventory snapshot must be an object")
        expected = {f.name for f in fields(cls)}   # fields() leaves out the ClassVar hooks
        if set(value) != expected:
            _fail(f"snapshot fields mismatch; missing={sorted(expected - set(value))}, extra={sorted(set(value) - expected)}")
        for name in ("blocking_issues", "assets", "points"):
            if not isinstance(value[name], (list, tuple)) or not all(isinstance(r, Mapping) for r in value[name]):
                _fail(f"{name} must be an array of objects")
        _coverage_tuple(value["coverage"])
        try:
            issues = tuple(BlockingIssue(**dict(r)) for r in value["blocking_issues"])
            assets = tuple(cls._asset_cls(**dict(r)) for r in value["assets"])
            points = tuple(ExternalPoint(**dict(r)) for r in value["points"])
        except TypeError:
            _fail("a record has missing or unknown fields")
        return cls(value["contract_version"], value["snapshot_id"], value["source_code"], value["connector_id"],
                   value["connector_version"], value["generated_at"], value["complete"], issues, assets, points,
                   value["evidence_origin"], value["scope"], dict(value["coverage"]), value["evidence_digest"],
                   value["content_hash"])


def parse_inventory_snapshot(value: Mapping[str, Any]) -> InventorySnapshot | InventorySnapshotV11:
    """Read a snapshot of either supported version, strictly. An unknown or missing version is an error."""
    if not isinstance(value, Mapping):
        _fail("inventory snapshot must be an object")
    version = value.get("contract_version")
    if version == CONTRACT_VERSION_1_0:
        return InventorySnapshot.from_mapping(value)
    if version == CONTRACT_VERSION:
        return InventorySnapshotV11.from_mapping(value)
    _fail(f"unsupported inventory contract_version (supported: {CONTRACT_VERSION_1_0}, {CONTRACT_VERSION})")


def upgrade_to_1_1(old: InventorySnapshot, *, evidence_origin: str, scope: str = "local_server",
                   evidence_digest: str | None = None) -> InventorySnapshotV11:
    """1.0 -> 1.1. The origin is stated by the caller (1.0 never recorded it) and the 1.0 ``complete`` flag is kept as is.
    Coverage is derived conservatively: local follows ``complete``; site is ``not_assessed`` (1.0 never assessed it)."""
    if not isinstance(old, InventorySnapshot):
        _fail("only an inventory/1.0 snapshot can be upgraded")
    return InventorySnapshotV11.build(
        snapshot_id=old.snapshot_id, source_code=old.source_code, connector_id=old.connector_id,
        connector_version=old.connector_version, generated_at=old.generated_at, complete=old.complete,
        evidence_origin=evidence_origin, scope=scope, local_coverage="complete" if old.complete else "incomplete",
        site_coverage="not_assessed", blocking_issues=old.blocking_issues, assets=old.assets, points=old.points,
        evidence_digest=evidence_digest)
