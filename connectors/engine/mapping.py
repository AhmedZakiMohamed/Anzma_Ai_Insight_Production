"""The approved Site Mapping: the explicit, per-site, reviewed table from source point ids to Core (asset, metric) and from source
alarm sources to Core event types. ONE implementation shared by every adapter; moved unchanged from the EBO connector, with the
adapter-specific format name and denied event types turned into a ``MappingPolicy``.

Rules (every one fails closed; each has a test):
  * ids are matched EXACTLY (dictionary lookup). Nothing is inferred from names, paths, prefixes or patterns.
  * ``review`` must be ``approved`` by the one named approver and carry the digest of the content it approved. Any change to
    the content changes the digest and therefore voids the approval. A draft or stale mapping can be checked (dry runs) but
    ``require_approved`` refuses it for anything that would be sent to Core.
  * ``origin`` is ``lab_restored_backup`` or ``live_customer_site`` (the evidence origins of ``inventory/1.1``). A mapping is
    bound to one origin and one ``source_code``; ``require_origin`` refuses a run that declares a different origin.
  * conversions come from the closed table in ``units`` that declares source and target unit; the target must be the metric's
    canonical unit.
  * event types an adapter's policy denies (for EBO: offline / link / camera availability) are refused.
The engine never creates, edits or approves a mapping and never maps a discovered asset or point by itself.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Protocol, runtime_checkable

from connectors.sdk import parse_inventory_snapshot
from connectors.sdk.inventory_v11 import EVIDENCE_ORIGINS
from connectors.sdk.quality import CORE_QUALITIES

from .units import CONVERSIONS, METRIC_CATALOGUE, METRIC_UNITS, conversions_for, finite, unit_dimension

APPROVER = "Ahmed Zaki"  # sole owner, reviewer, validator and approver of a Site Mapping; nobody else can approve one
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_ENTRIES = 5000

QUALITIES = CORE_QUALITIES  # the ONE quality vocabulary (SDK); the mapping can never name UNKNOWN, so unknown never becomes GOOD
SEVERITIES = ("INFO", "WARNING", "CRITICAL")

_CODE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.\-]{0,63}")
_EVENT = re.compile(r"[a-z][a-z0-9_]{0,62}")
_HASH = re.compile(r"sha256:[0-9a-f]{64}")
_UTC = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?Z")
_TOP = {"format", "source_code", "building_code", "origin", "inventory_snapshot_ref", "points", "alarm_sources", "review"}
_POINT = {"point_external_id", "asset_external_id", "metric_code", "source_unit", "conversion", "quality_rules"}
_ALARM = {"alarm_source_id", "asset_external_id", "transition_map", "severity_map"}
_REVIEW = {"status", "approved_by", "approved_at", "approved_digest"}


@dataclass(frozen=True)
class MappingPolicy:
    """What differs per adapter: the mapping document's format name and the event types the adapter refuses to map."""
    format_name: str
    denied_event_types: frozenset[str] = frozenset()
    denied_message: str = "the event type is not supported by this adapter"


class MappingError(ValueError):
    """Invalid mapping. Messages name the rule and an entry NUMBER, never an id or a value."""


class MappingNotApproved(MappingError):
    pass


def _fail(message: str) -> "None":
    raise MappingError(message)


@dataclass(frozen=True)
class PointMapping:
    point_external_id: str
    asset_external_id: str
    metric_code: str
    source_unit: str
    conversion: str
    quality_rules: Mapping[str, str]

    @property
    def unit(self) -> str:
        return METRIC_UNITS[self.metric_code]

    def convert(self, value: float) -> float:
        return CONVERSIONS[self.conversion][2](value)


@dataclass(frozen=True)
class AlarmSourceMapping:
    alarm_source_id: str
    asset_external_id: str
    transition_map: Mapping[str, str]   # EBO transition token -> Core event_type
    severity_map: Mapping[str, str]     # EBO priority token -> INFO|WARNING|CRITICAL


@dataclass(frozen=True)
class SiteMapping:
    source_code: str
    building_code: str
    origin: str
    inventory_snapshot_ref: str
    points: tuple[PointMapping, ...]
    alarm_sources: tuple[AlarmSourceMapping, ...]
    review: Mapping[str, Any]
    digest: str  # sha256 of the canonical content (everything except ``review``)

    def point(self, point_external_id: str) -> PointMapping | None:
        return self._points.get(point_external_id)

    def alarm_source(self, alarm_source_id: str) -> AlarmSourceMapping | None:
        return self._alarms.get(alarm_source_id)

    def __post_init__(self) -> None:  # exact-id indexes; frozen dataclass, so set through object.__setattr__
        object.__setattr__(self, "_points", {p.point_external_id: p for p in self.points})
        object.__setattr__(self, "_alarms", {a.alarm_source_id: a for a in self.alarm_sources})

    @property
    def approved(self) -> bool:
        r = self.review
        return (r.get("status") == "approved" and r.get("approved_by") == APPROVER and r.get("approved_digest") == self.digest)

    def require_approved(self) -> None:
        """Gate for anything that would be sent to Core. A draft, a wrong approver, or content that changed after approval is refused."""
        if not self.approved:
            raise MappingNotApproved("the site mapping is not approved for this content (draft, wrong approver or changed after approval)")

    def require_origin(self, origin: str, source_code: str) -> None:
        """Lab and live never cross: the run must declare the mapping's own origin and source code."""
        if origin != self.origin or source_code != self.source_code:
            raise MappingError("the declared origin/source_code differ from the mapping's; lab and live mappings never cross")


def canonical_content(doc: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in doc.items() if k != "review"}


def compute_digest(doc: Mapping[str, Any]) -> str:
    """sha256 over the canonical JSON of every field except ``review``. Any edit to ids, units, rules, origin or source changes it."""
    blob = json.dumps(canonical_content(doc), sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return "sha256:" + hashlib.sha256(blob).hexdigest()


def _str_map(value: Any, where: str, allowed: tuple[str, ...] | None = None, pattern: re.Pattern | None = None) -> dict[str, str]:
    if not isinstance(value, dict) or not value:
        _fail(f"{where} must be a non-empty object")
    out = {}
    for token, target in value.items():
        if not isinstance(token, str) or not token or len(token) > 128 or not isinstance(target, str):
            _fail(f"{where} has a malformed entry")
        if allowed is not None and target not in allowed:
            _fail(f"{where} maps to a value that is not one of {', '.join(allowed)}")
        if pattern is not None and not pattern.fullmatch(target):
            _fail(f"{where} maps to a malformed value")
        out[token] = target
    return out


def _exact_id(value: Any, where: str) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= 128 or value != value.strip():
        _fail(f"{where} must be an exact id of 1-128 characters with no surrounding whitespace")
    return value


def parse_mapping(doc: Any, policy: MappingPolicy) -> SiteMapping:
    if not isinstance(doc, dict):
        _fail("mapping must be a JSON object")
    if doc.get("format") != policy.format_name:
        _fail(f"format must be {policy.format_name}")
    if set(doc) - _TOP or _TOP - set(doc):
        _fail("mapping fields mismatch (unknown or missing top-level field)")
    for name in ("source_code", "building_code"):
        if not isinstance(doc[name], str) or not _CODE.fullmatch(doc[name]):
            _fail(f"{name} is malformed")
    if doc["origin"] not in EVIDENCE_ORIGINS:
        _fail("origin must be lab_restored_backup or live_customer_site")
    if not isinstance(doc["inventory_snapshot_ref"], str) or not _HASH.fullmatch(doc["inventory_snapshot_ref"]):
        _fail("inventory_snapshot_ref must be the sha256:<hex> content_hash of the reviewed inventory snapshot")
    if not isinstance(doc["points"], list) or not isinstance(doc["alarm_sources"], list):
        _fail("points and alarm_sources must be arrays")
    if len(doc["points"]) + len(doc["alarm_sources"]) > MAX_ENTRIES:
        _fail("mapping is too large")

    points, seen_ids, seen_keys = [], set(), set()
    for n, raw in enumerate(doc["points"], 1):
        where = f"points[{n}]"
        if not isinstance(raw, dict) or set(raw) != _POINT:
            _fail(f"{where}: fields must be exactly {', '.join(sorted(_POINT))}")
        pid, aid = _exact_id(raw["point_external_id"], f"{where}.point_external_id"), _exact_id(raw["asset_external_id"], f"{where}.asset_external_id")
        metric = raw["metric_code"]
        if not isinstance(metric, str) or metric not in METRIC_UNITS:
            _fail(f"{where}: metric_code is not a known Core metric (known: {', '.join(METRIC_UNITS)})")
        definition = METRIC_CATALOGUE[metric]
        conv = raw["conversion"]
        usable = ", ".join(conversions_for(metric))
        if not isinstance(conv, str) or conv not in CONVERSIONS:
            _fail(f"{where}: conversion is not in the closed conversion table (for {metric} use one of: {usable})")
        src, target, _ = CONVERSIONS[conv]
        if raw["source_unit"] != src:
            _fail(f"{where}: source_unit does not match the conversion's declared source unit ('{src}')")
        if target != definition.unit:
            _fail(f"{where}: the conversion's target unit is not the metric's canonical unit: {conv} produces {target} "
                  f"({unit_dimension(target)}) but {metric} is {definition.unit} ({definition.dimension}); use one of: {usable}")
        if pid in seen_ids:
            _fail(f"{where}: duplicate point_external_id")
        if (aid, metric) in seen_keys:
            _fail(f"{where}: another point already maps to this asset and metric (Core keys telemetry by asset and metric)")
        seen_ids.add(pid), seen_keys.add((aid, metric))
        points.append(PointMapping(pid, aid, metric, src, conv, _str_map(raw["quality_rules"], f"{where}.quality_rules", QUALITIES)))

    alarms, seen_alarm = [], set()
    for n, raw in enumerate(doc["alarm_sources"], 1):
        where = f"alarm_sources[{n}]"
        if not isinstance(raw, dict) or set(raw) != _ALARM:
            _fail(f"{where}: fields must be exactly {', '.join(sorted(_ALARM))}")
        sid, aid = _exact_id(raw["alarm_source_id"], f"{where}.alarm_source_id"), _exact_id(raw["asset_external_id"], f"{where}.asset_external_id")
        if sid in seen_alarm:
            _fail(f"{where}: duplicate alarm_source_id")
        seen_alarm.add(sid)
        transitions = _str_map(raw["transition_map"], f"{where}.transition_map", pattern=_EVENT)
        if any(t in policy.denied_event_types for t in transitions.values()):
            _fail(f"{where}: {policy.denied_message}")
        alarms.append(AlarmSourceMapping(sid, aid, transitions, _str_map(raw["severity_map"], f"{where}.severity_map", SEVERITIES)))

    review = doc["review"]
    if not isinstance(review, dict) or set(review) - _REVIEW or "status" not in review:
        _fail("review must be an object with status and, once approved, approved_by, approved_at and approved_digest")
    if review["status"] not in ("draft", "approved"):
        _fail("review.status must be draft or approved")
    if review["status"] == "approved":
        if set(review) != _REVIEW:
            _fail("an approved review needs status, approved_by, approved_at and approved_digest")
        if not isinstance(review["approved_at"], str) or not _UTC.fullmatch(review["approved_at"]):
            _fail("review.approved_at must be RFC 3339 UTC with a trailing Z")
        if not isinstance(review["approved_digest"], str) or not _HASH.fullmatch(review["approved_digest"]):
            _fail("review.approved_digest is malformed")
    return SiteMapping(doc["source_code"], doc["building_code"], doc["origin"], doc["inventory_snapshot_ref"],
                       tuple(points), tuple(alarms), dict(review), compute_digest(doc))


def load_mapping(path: Path, policy: MappingPolicy) -> SiteMapping:
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            _fail("mapping file is too large")
        doc = json.loads(path.read_text(encoding="utf-8"), parse_constant=lambda _c: _fail("non-finite number in mapping"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        raise MappingError("could not read the mapping file") from None
    return parse_mapping(doc, policy)


# --------------------------------------------------------------------------- inventory cross-check and gaps
NUMERIC_TYPES = ("float", "integer")


def load_snapshot(path: Path):
    try:
        if path.stat().st_size > 64 * 1024 * 1024:
            raise MappingError("inventory snapshot file is too large")
        return parse_inventory_snapshot(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        raise MappingError("could not read the inventory snapshot file") from None
    except ValueError as exc:  # InventoryValidationError: fixed texts, no ids
        raise MappingError(f"not a valid inventory snapshot: {exc}") from None


def check_against_inventory(mapping: SiteMapping, snapshot) -> list[str]:
    """Problems found (fixed texts and entry numbers only). Empty list = the mapping is consistent with the reviewed inventory."""
    problems: list[str] = []
    if snapshot.content_hash != mapping.inventory_snapshot_ref:
        problems.append("inventory_snapshot_ref does not match the inventory snapshot's content_hash")
    origin = getattr(snapshot, "evidence_origin", None)
    if origin is None:
        problems.append("the inventory snapshot has no evidence_origin (inventory/1.0); origin cannot be confirmed")
    elif origin != mapping.origin:
        problems.append("the inventory snapshot's evidence_origin differs from the mapping's origin (lab and live never cross)")
    if snapshot.source_code != mapping.source_code:
        problems.append("the inventory snapshot's source_code differs from the mapping's source_code")
    points = {p.external_id: p for p in snapshot.points}
    assets = {a.external_id for a in snapshot.assets}
    for n, pm in enumerate(mapping.points, 1):
        pt = points.get(pm.point_external_id)
        if pt is None:
            problems.append(f"points[{n}]: the point is not in the inventory snapshot")
            continue
        if pt.data_type not in NUMERIC_TYPES:
            problems.append(f"points[{n}]: the inventory data_type is not numeric (boolean, enum and string points are not telemetry)")
        if pt.asset_external_id != pm.asset_external_id:
            problems.append(f"points[{n}]: the point belongs to a different inventory asset than the mapping states")
        if pt.unit and pt.unit != pm.source_unit:
            problems.append(f"points[{n}]: the inventory unit differs from the declared source_unit")
    for n, am in enumerate(mapping.alarm_sources, 1):
        if am.asset_external_id not in assets:
            problems.append(f"alarm_sources[{n}]: the asset is not in the inventory snapshot")
    return problems


@dataclass(frozen=True)
class MappingGaps:
    """Discovered-but-unmapped inventory, as counts (offline; no EBO call; nothing sent anywhere)."""
    assets_total: int
    assets_without_mapped_points: int
    numeric_points_total: int
    numeric_points_unmapped: int
    mapped_points_missing_from_inventory: int
    mapped_points_not_numeric: int

    def to_mapping(self) -> dict[str, int]:
        return dict(self.__dict__)


def mapping_gaps(mapping: SiteMapping, snapshot) -> tuple[MappingGaps, dict[str, list[str]]]:
    """(counts, detail). ``detail`` holds real ids and is meant for a LOCAL 0600 file only; the terminal shows the counts."""
    points = {p.external_id: p for p in snapshot.points}
    mapped_assets = {points[p.point_external_id].asset_external_id for p in mapping.points if p.point_external_id in points}
    numeric = [p for p in snapshot.points if p.data_type in NUMERIC_TYPES]
    unmapped = [p.external_id for p in numeric if mapping.point(p.external_id) is None]
    no_points = [a.external_id for a in snapshot.assets if a.external_id not in mapped_assets]
    missing = [p.point_external_id for p in mapping.points if p.point_external_id not in points]
    not_numeric = [p.point_external_id for p in mapping.points if p.point_external_id in points and points[p.point_external_id].data_type not in NUMERIC_TYPES]
    counts = MappingGaps(len(snapshot.assets), len(no_points), len(numeric), len(unmapped), len(missing), len(not_numeric))
    return counts, {"assets_without_mapped_points": no_points, "numeric_points_unmapped": unmapped,
                    "mapped_points_missing_from_inventory": missing, "mapped_points_not_numeric": not_numeric}


@runtime_checkable
class PointMapper(Protocol):
    """What processing needs from a mapping: exact-id lookups only. ``SiteMapping`` is the one implementation."""

    source_code: str
    origin: str
    digest: str

    def point(self, point_external_id: str) -> PointMapping | None: ...
    def alarm_source(self, alarm_source_id: str) -> AlarmSourceMapping | None: ...
