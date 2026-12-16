"""Vendor-neutral inventory snapshot: what a source system contains, never what it currently reads.

A snapshot lists assets and points (identity, type, parent, unit, descriptive metadata) and states whether the walk that
produced it was complete. It carries no point values, no quality and no telemetry timestamps; those belong to the
telemetry/state capabilities, not to inventory.

Rules enforced on construction (``InventoryValidationError``; messages never contain an id or a name):
  * ids are non-empty strings of at most ``MAX_ID_LENGTH`` characters; longer ids are rejected, never truncated;
  * asset ids are unique, point ids are unique (asset and point id spaces are separate);
  * every point references a listed asset; every parent references a different listed asset; no parent cycles;
  * ``complete=True`` is impossible while ``blocking_issues`` exist, and ``complete=False`` needs at least one issue so
    an incomplete result is never silent;
  * ``content_hash`` must equal the hash recomputed from the content (tampering is detected on construction).

Hashed content (``content_hash`` = ``"sha256:" + hex``), computed over canonical JSON (sorted keys, no whitespace,
ASCII-escaped, UTF-8) of exactly this object:

    {"contract_version", "source_code", "connector_id", "connector_version", "complete",
     "blocking_issues": [{"kind","code","count"}, ...]            sorted by (kind, code),
     "assets": [{"external_id","asset_type","name","parent_external_id","location","metadata"}, ...]  sorted by external_id,
     "points": [{"external_id","asset_external_id","data_type","name","unit","metadata"}, ...]        sorted by external_id}

NOT hashed: ``content_hash`` itself, ``snapshot_id`` and ``generated_at``. They identify one run, so two runs that
saw the same inventory hash the same; the consequence is that edits to those two fields are not detected by the hash.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any, Mapping

from .contracts import ExternalAsset, ExternalPoint, _require_utc

CONTRACT_VERSION = "inventory/1.0"
MAX_ID_LENGTH = 128
HASHED_FIELDS = ("contract_version", "source_code", "connector_id", "connector_version", "complete",
                 "blocking_issues", "assets", "points")
# Inventory describes structure only. Metadata may not smuggle in live values or telemetry timestamps.
FORBIDDEN_METADATA_KEYS = frozenset({
    "value", "values", "current_value", "present_value", "last_value", "reading", "state", "quality",
    "timestamp", "timestamps", "time", "ts", "last_updated", "updated_at", "last_seen", "observed_at"})
_SOURCE = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
_CONNECTOR_ID = re.compile(r"[a-z0-9][a-z0-9._-]{1,127}")
_VERSION = re.compile(r"\d+\.\d+\.\d+")
_ISSUE_KIND = re.compile(r"[a-z][a-z0-9_]{0,31}")
_ISSUE_CODE = re.compile(r"[A-Za-z0-9_:.-]{1,64}")
_HASH = re.compile(r"sha256:[0-9a-f]{64}")


class InventoryValidationError(ValueError):
    """An inventory snapshot broke a contract rule. The message never includes an id, a name or a value."""


def _fail(message: str) -> None:
    raise InventoryValidationError(message)


def _check_id(label: str, value: Any) -> None:
    if not isinstance(value, str) or not value.strip():
        _fail(f"{label} must be a non-empty string")
    if len(value) > MAX_ID_LENGTH:
        _fail(f"{label} is longer than {MAX_ID_LENGTH} characters (rejected, not truncated)")


def _check_text(label: str, value: Any, *, optional: bool = True) -> None:
    if value is None and optional:
        return
    if not isinstance(value, str):
        _fail(f"{label} must be a string")


def _check_metadata(label: str, value: Any) -> None:
    if value is None:
        return
    if not isinstance(value, Mapping) or not all(isinstance(k, str) for k in value):
        _fail(f"{label} metadata must be an object with string keys")
    if any(k.lower() in FORBIDDEN_METADATA_KEYS for k in value):
        _fail(f"{label} metadata carries a live value or timestamp key, which inventory does not allow")
    try:
        json.dumps(value, allow_nan=False)
    except (TypeError, ValueError):
        _fail(f"{label} metadata must be plain JSON data")


@dataclass(frozen=True)
class BlockingIssue:
    """One reason a snapshot cannot be treated as complete. Counts and fixed codes only; never an id or a name."""
    kind: str    # e.g. "incomplete_reason", "error_code", "error_relation"
    code: str    # e.g. "unrelated_error", "TIMEOUT", "00:unrelated"
    count: int

    def __post_init__(self) -> None:
        if not isinstance(self.kind, str) or not _ISSUE_KIND.fullmatch(self.kind):
            _fail("blocking issue kind must be a short lowercase token")
        if not isinstance(self.code, str) or not _ISSUE_CODE.fullmatch(self.code):
            _fail("blocking issue code must be a short token without ids or spaces")
        if isinstance(self.count, bool) or not isinstance(self.count, int) or self.count < 1:
            _fail("blocking issue count must be a positive integer")

    def to_mapping(self) -> dict[str, Any]:
        return {"kind": self.kind, "code": self.code, "count": self.count}


def _asset_mapping(a: ExternalAsset) -> dict[str, Any]:
    return {"external_id": a.external_id, "asset_type": a.asset_type, "name": a.name,
            "parent_external_id": a.parent_external_id, "location": a.location,
            "metadata": None if a.metadata is None else dict(a.metadata)}


def _point_mapping(p: ExternalPoint) -> dict[str, Any]:
    return {"external_id": p.external_id, "asset_external_id": p.asset_external_id, "data_type": p.data_type,
            "name": p.name, "unit": p.unit, "metadata": None if p.metadata is None else dict(p.metadata)}


def compute_content_hash(*, contract_version: str, source_code: str, connector_id: str, connector_version: str,
                         complete: bool, blocking_issues: tuple[BlockingIssue, ...],
                         assets: tuple[ExternalAsset, ...], points: tuple[ExternalPoint, ...]) -> str:
    body = {
        "contract_version": contract_version, "source_code": source_code, "connector_id": connector_id,
        "connector_version": connector_version, "complete": complete,
        "blocking_issues": [i.to_mapping() for i in sorted(blocking_issues, key=lambda i: (i.kind, i.code))],
        "assets": [_asset_mapping(a) for a in sorted(assets, key=lambda a: str(a.external_id))],
        "points": [_point_mapping(p) for p in sorted(points, key=lambda p: str(p.external_id))],
    }
    try:
        raw = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    except (TypeError, ValueError):
        raise InventoryValidationError("snapshot content is not plain JSON data") from None
    return "sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class InventorySnapshot:
    contract_version: str
    snapshot_id: str
    source_code: str
    connector_id: str
    connector_version: str
    generated_at: str                       # ISO-8601, timezone-aware UTC
    complete: bool
    blocking_issues: tuple[BlockingIssue, ...]
    assets: tuple[ExternalAsset, ...]
    points: tuple[ExternalPoint, ...]
    content_hash: str

    def __post_init__(self) -> None:
        if self.contract_version != CONTRACT_VERSION:
            _fail(f"contract_version must be {CONTRACT_VERSION}")
        _check_id("snapshot_id", self.snapshot_id)
        if not isinstance(self.source_code, str) or not _SOURCE.fullmatch(self.source_code):
            _fail("source_code must be a short lowercase source identifier")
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
        self._check_assets()
        self._check_points()
        if not isinstance(self.content_hash, str) or not _HASH.fullmatch(self.content_hash):
            _fail("content_hash must be sha256:<64 hex>")
        if self.content_hash != self.expected_hash():
            _fail("content_hash does not match the content (snapshot was altered or built incorrectly)")

    def _check_assets(self) -> None:
        ids: set[str] = set()
        for a in self.assets:
            if not isinstance(a, ExternalAsset):
                _fail("assets must contain ExternalAsset records")
            _check_id("asset external_id", a.external_id)
            if a.external_id in ids:
                _fail("asset ids must be unique (duplicate found)")
            ids.add(a.external_id)
            _check_text("asset asset_type", a.asset_type, optional=False)
            if not a.asset_type.strip():
                _fail("asset asset_type must not be empty")
            _check_text("asset name", a.name)
            _check_text("asset location", a.location)
            _check_metadata("asset", a.metadata)
        parents: dict[str, str] = {}
        for a in self.assets:
            if a.parent_external_id is None:
                continue
            _check_id("parent_external_id", a.parent_external_id)
            if a.parent_external_id == a.external_id:
                _fail("an asset cannot be its own parent")
            if a.parent_external_id not in ids:
                _fail("every parent asset must be a listed asset (dangling parent reference)")
            parents[a.external_id] = a.parent_external_id
        for start in parents:  # parent chains must end; a cycle would never reach a root
            seen, node = {start}, parents.get(start)
            while node is not None:
                if node in seen:
                    _fail("asset parent references form a cycle")
                seen.add(node)
                node = parents.get(node)

    def _check_points(self) -> None:
        asset_ids = {a.external_id for a in self.assets}
        ids: set[str] = set()
        for p in self.points:
            if not isinstance(p, ExternalPoint):
                _fail("points must contain ExternalPoint records")
            _check_id("point external_id", p.external_id)
            if p.external_id in ids:
                _fail("point ids must be unique (duplicate found)")
            ids.add(p.external_id)
            _check_id("point asset_external_id", p.asset_external_id)
            if p.asset_external_id not in asset_ids:
                _fail("every point must reference a listed asset (dangling asset reference)")
            _check_text("point data_type", p.data_type, optional=False)
            if not p.data_type.strip():
                _fail("point data_type must not be empty")
            _check_text("point name", p.name)
            _check_text("point unit", p.unit)
            _check_metadata("point", p.metadata)

    def expected_hash(self) -> str:
        return compute_content_hash(
            contract_version=self.contract_version, source_code=self.source_code, connector_id=self.connector_id,
            connector_version=self.connector_version, complete=self.complete, blocking_issues=self.blocking_issues,
            assets=self.assets, points=self.points)

    @classmethod
    def build(cls, *, snapshot_id: str, source_code: str, connector_id: str, connector_version: str,
              generated_at: str, complete: bool, blocking_issues: tuple[BlockingIssue, ...] = (),
              assets: tuple[ExternalAsset, ...] = (), points: tuple[ExternalPoint, ...] = ()) -> "InventorySnapshot":
        """Normalise order (by id), compute the hash and validate. The normal way to create a snapshot."""
        issues = tuple(sorted(blocking_issues, key=lambda i: (i.kind, i.code))) if isinstance(blocking_issues, tuple) else blocking_issues
        if not isinstance(assets, tuple) or not isinstance(points, tuple):
            _fail("assets and points must be tuples")
        if not all(isinstance(a, ExternalAsset) for a in assets) or not all(isinstance(p, ExternalPoint) for p in points):
            _fail("assets and points must contain ExternalAsset / ExternalPoint records")
        if not isinstance(issues, tuple) or not all(isinstance(i, BlockingIssue) for i in issues):
            _fail("blocking_issues must be a tuple of BlockingIssue records")
        assets = tuple(sorted(assets, key=lambda a: str(a.external_id)))
        points = tuple(sorted(points, key=lambda p: str(p.external_id)))
        digest = compute_content_hash(
            contract_version=CONTRACT_VERSION, source_code=source_code, connector_id=connector_id,
            connector_version=connector_version, complete=complete, blocking_issues=issues, assets=assets, points=points)
        return cls(CONTRACT_VERSION, snapshot_id, source_code, connector_id, connector_version, generated_at,
                   complete, issues, assets, points, digest)

    def to_mapping(self) -> dict[str, Any]:
        return {"contract_version": self.contract_version, "snapshot_id": self.snapshot_id,
                "source_code": self.source_code, "connector_id": self.connector_id,
                "connector_version": self.connector_version, "generated_at": self.generated_at,
                "complete": self.complete, "blocking_issues": [i.to_mapping() for i in self.blocking_issues],
                "assets": [_asset_mapping(a) for a in self.assets], "points": [_point_mapping(p) for p in self.points],
                "content_hash": self.content_hash}

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "InventorySnapshot":
        """Strict reader: unknown or missing fields, bad rules or a hash mismatch raise InventoryValidationError."""
        if not isinstance(value, Mapping):
            _fail("inventory snapshot must be an object")
        expected = set(cls.__dataclass_fields__)
        if set(value) != expected:
            _fail(f"snapshot fields mismatch; missing={sorted(expected - set(value))}, extra={sorted(set(value) - expected)}")
        for name in ("blocking_issues", "assets", "points"):
            if not isinstance(value[name], (list, tuple)) or not all(isinstance(r, Mapping) for r in value[name]):
                _fail(f"{name} must be an array of objects")
        try:
            issues = tuple(BlockingIssue(**dict(r)) for r in value["blocking_issues"])
            assets = tuple(ExternalAsset(**dict(r)) for r in value["assets"])
            points = tuple(ExternalPoint(**dict(r)) for r in value["points"])
        except TypeError:
            _fail("a record has missing or unknown fields")
        return cls(value["contract_version"], value["snapshot_id"], value["source_code"], value["connector_id"],
                   value["connector_version"], value["generated_at"], value["complete"], issues, assets, points,
                   value["content_hash"])
