"""Reusable adapter conformance checks.

Each ``check_*`` function returns a list of ``Violation`` (empty = conforms); ``run_conformance`` runs all of them and
``assert_conforms`` raises ``AssertionError`` listing every violation, so any adapter's own test is a single call. Checks are
offline: the caller supplies in-process probes (a stubbed client, a loopback fixture server). Nothing here contacts a real system.

What is checked: manifest/descriptor validity and agreement; that declared capabilities are implemented and undeclared ones are not
(or refuse with ``UNSUPPORTED_CAPABILITY``); the read-only policy; typed results; error classification and credential redaction;
timestamp and quality honesty; and that results can become Core ingestion 1.0 records without inventing a quality.
The read-only name scan is a HEURISTIC safety net, not proof: an adapter's reviewed operation allowlist is the real control.
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping

from .capabilities import (CAPABILITY_METHODS, DISCOVERY_ASSETS, DISCOVERY_POINTS, DISCOVERY_RAW_TREE, EVENTS_HISTORY, EVENTS_SUBSCRIPTION,
                           READING_CAPABILITIES, STATE_CURRENT, TELEMETRY_CURRENT, TELEMETRY_HISTORY, UnknownCapability,
                           manifest_capabilities)
from .contracts import (CanonicalEvent, ConnectorLifecycle, ConnectorManifest, ExternalAsset, ExternalPoint, Page,
                        StateObservation, TelemetryReading)
from .descriptor import AdapterDescriptor, DescriptorError
from .inventory_v12 import ExternalNode
from .errors import ConnectorFailure, ErrorCategory, classify_exception
from .quality import CORE_QUALITIES, SDK_QUALITIES, UNKNOWN, quality_for_core

CORE_QUALITIES_SET = frozenset(CORE_QUALITIES)

MAX_ID = 128   # Core ingestion 1.0: ids are 1..128 characters
_WRITE_PREFIXES = ("write", "set_", "send", "put", "post", "delete", "remove", "update", "create", "control", "command",
                   "actuate", "execute", "invoke", "acknowledge", "ack_", "override", "reset", "start", "stop", "enable",
                   "disable", "toggle", "trigger", "push", "upload", "publish_")


@dataclass(frozen=True)
class Violation:
    rule: str
    detail: str

    def __str__(self) -> str:
        return f"[{self.rule}] {self.detail}"


@dataclass
class ConformanceReport:
    violations: list[Violation] = field(default_factory=list)
    checked: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.violations


def _v(rule: str, detail: str) -> Violation:
    return Violation(rule, detail)


# --------------------------------------------------------------------------------------------------- manifest/descriptor
def check_manifest_and_descriptor(manifest: ConnectorManifest, descriptor: AdapterDescriptor) -> list[Violation]:
    out: list[Violation] = []
    try:
        manifest_capabilities(manifest)
    except UnknownCapability as exc:
        out.append(_v("manifest.capabilities", str(exc)))
    try:
        descriptor.check_against(manifest)
    except (DescriptorError, UnknownCapability) as exc:
        out.append(_v("descriptor.agreement", str(exc)))
    if not descriptor.read_only:
        out.append(_v("read_only.policy", "descriptor does not declare the read_only operation policy"))
    return out


# --------------------------------------------------------------------------------------------- declared vs implemented
def _has(adapter: object, method: str) -> bool:
    return callable(getattr(adapter, method, None))


def check_capabilities_implemented(adapter: object, descriptor: AdapterDescriptor) -> list[Violation]:
    out: list[Violation] = []
    declared = set(descriptor.capability_names)
    if not isinstance(adapter, ConnectorLifecycle):
        out.append(_v("lifecycle", "adapter does not implement ConnectorLifecycle (manifest, test_connection, health)"))
    for capability, methods in CAPABILITY_METHODS.items():
        for method in methods:
            present = _has(adapter, method)
            if capability in declared and not present:
                out.append(_v("capability.missing", f"{capability} is declared but {method}() is not implemented"))
            if capability not in declared and present:
                out.append(_v("capability.undeclared", f"{method}() exists but {capability} is not declared (declare it or refuse with UNSUPPORTED_CAPABILITY)"))
    return out


def check_unsupported_behavior(adapter: object, descriptor: AdapterDescriptor,
                               unsupported_probes: Mapping[str, Callable[[], object]] | None = None) -> list[Violation]:
    """An undeclared capability that an adapter still exposes must refuse with UNSUPPORTED_CAPABILITY, never return an empty result."""
    out: list[Violation] = []
    for capability, probe in (unsupported_probes or {}).items():
        if capability in descriptor.capability_names:
            out.append(_v("unsupported.probe", f"{capability} is declared; an 'unsupported' probe makes no sense for it"))
            continue
        try:
            probe()
        except ConnectorFailure as exc:
            if exc.category is not ErrorCategory.UNSUPPORTED_CAPABILITY:
                out.append(_v("unsupported.category", f"{capability} refused with {exc.category.value}, expected UNSUPPORTED_CAPABILITY"))
        except Exception as exc:  # noqa: BLE001
            out.append(_v("unsupported.category", f"{capability} raised {type(exc).__name__} instead of an UNSUPPORTED_CAPABILITY failure"))
        else:
            out.append(_v("unsupported.silent", f"{capability} is undeclared but returned a result instead of refusing"))
    return out


# ------------------------------------------------------------------------------------------------------------ read-only
def check_read_only(adapter: object, descriptor: AdapterDescriptor, allow: Iterable[str] = ()) -> list[Violation]:
    """Heuristic scan of the adapter's public callables for write/control-looking names. ``allow`` lists reviewed exceptions."""
    out: list[Violation] = []
    allowed = set(allow)
    if not descriptor.read_only:
        out.append(_v("read_only.policy", "operation_policy is not read_only"))
    for name in dir(adapter):
        if name.startswith("_") or name in allowed or not _has(adapter, name):
            continue
        if name.lower().startswith(_WRITE_PREFIXES):
            out.append(_v("read_only.name", f"public method {name}() looks like a write/control operation (allow it explicitly after review)"))
    return out


# ------------------------------------------------------------------------------------------------------- typed contracts
_ITEM_TYPE: Mapping[str, type] = {DISCOVERY_ASSETS: ExternalAsset, DISCOVERY_POINTS: ExternalPoint, DISCOVERY_RAW_TREE: ExternalNode,
                                  TELEMETRY_HISTORY: TelemetryReading, EVENTS_HISTORY: CanonicalEvent,
                                  TELEMETRY_CURRENT: TelemetryReading, STATE_CURRENT: StateObservation}
_PAGED = {DISCOVERY_ASSETS, DISCOVERY_POINTS, DISCOVERY_RAW_TREE, TELEMETRY_HISTORY, EVENTS_HISTORY}


def check_typed_responses(descriptor: AdapterDescriptor, probes: Mapping[str, Callable[[], object]]) -> tuple[list[Violation], dict[str, list]]:
    """Run one probe per declared capability. Returns (violations, items returned per capability) for the honesty checks."""
    out: list[Violation] = []
    items: dict[str, list] = {}
    for capability in descriptor.capability_names:
        probe = probes.get(capability)
        if probe is None:
            out.append(_v("response.no_probe", f"no conformance probe supplied for declared capability {capability}"))
            continue
        try:
            result = probe()
        except Exception as exc:  # noqa: BLE001
            out.append(_v("response.raised", f"{capability} probe raised {type(exc).__name__}"))
            continue
        if capability == EVENTS_SUBSCRIPTION:
            if not hasattr(result, "__aiter__"):
                out.append(_v("response.type", f"{capability} must return an async iterator"))
            continue
        if capability in _PAGED:
            if not isinstance(result, Page):
                out.append(_v("response.type", f"{capability} must return a Page, got {type(result).__name__}"))
                continue
            returned = list(result.items)
        else:
            if not isinstance(result, tuple):
                out.append(_v("response.type", f"{capability} must return a tuple, got {type(result).__name__}"))
                continue
            returned = list(result)
        wrong = [type(i).__name__ for i in returned if not isinstance(i, _ITEM_TYPE[capability])]
        if wrong:
            out.append(_v("response.item_type", f"{capability} returned {sorted(set(wrong))}, expected {_ITEM_TYPE[capability].__name__}"))
        items[capability] = returned
    return out, items


# ---------------------------------------------------------------------------------------------------- error classification
def check_error_classification(cases: Mapping[str, tuple[BaseException, ErrorCategory]], *, secrets: Iterable[str] = ()) -> list[Violation]:
    """``cases``: name -> (an exception the adapter really raised, the category it must classify as). No credential may appear in it."""
    out: list[Violation] = []
    secrets = tuple(s for s in secrets if s)
    for name, (exc, expected) in cases.items():
        got = classify_exception(exc)
        if got is not expected:
            out.append(_v("error.category", f"{name}: classified {got.value}, expected {expected.value}"))
        text = f"{exc} {getattr(exc, 'diagnostics', '')}"
        if any(s in text for s in secrets):
            out.append(_v("error.leak", f"{name}: the error text contains a credential"))
    return out


# ------------------------------------------------------------------------------------------ timestamp / quality honesty
def check_timestamp_and_quality_honesty(descriptor: AdapterDescriptor, returned: Mapping[str, list]) -> list[Violation]:
    out: list[Violation] = []
    declared_readings = set(descriptor.capability_names) & READING_CAPABILITIES
    if declared_readings and descriptor.timestamps.availability != "provided":
        out.append(_v("timestamp.honesty", "reading capabilities are declared but source timestamps are not declared as provided"))
    for capability, items in returned.items():
        if capability not in READING_CAPABILITIES:
            continue
        for item in items:
            quality = getattr(item, "quality", UNKNOWN)
            if quality not in SDK_QUALITIES:
                out.append(_v("quality.vocabulary", f"{capability}: quality {quality!r} is outside GOOD/UNCERTAIN/BAD/UNKNOWN"))
            elif descriptor.quality.availability != "provided" and quality != UNKNOWN:
                out.append(_v("quality.honesty", f"{capability}: quality {quality} reported although the descriptor says quality is {descriptor.quality.availability}"))
            observed = getattr(item, "observed_at", None)
            received = getattr(item, "received_at", None)
            if observed is not None and received is not None and observed == received and descriptor.timestamps.source != "source_system":
                out.append(_v("timestamp.honesty", f"{capability}: observed_at equals received_at without a source-system timestamp"))
    return out


# ------------------------------------------------------------------------------------- Core ingestion 1.0 compatibility
def check_core_compatibility(returned: Mapping[str, list]) -> list[Violation]:
    """Results must be expressible as ingest 1.0 records without inventing data: ids 1..128 characters, finite numeric telemetry
    values, and a quality that is either sendable or explicitly UNKNOWN (dropped, never defaulted to GOOD)."""
    out: list[Violation] = []
    for capability, items in returned.items():
        for item in items:
            for attr in ("point_external_id", "asset_external_id", "external_event_id", "external_id"):
                value = getattr(item, attr, None)
                if isinstance(value, str) and not 1 <= len(value) <= MAX_ID:
                    out.append(_v("core.id_length", f"{capability}: {attr} must be 1..{MAX_ID} characters"))
            if capability in (TELEMETRY_CURRENT, TELEMETRY_HISTORY):
                value = getattr(item, "value", None)
                if isinstance(value, (int, float)) and not isinstance(value, bool) and not math.isfinite(value):
                    out.append(_v("core.value", f"{capability}: telemetry value is not finite"))
            quality = getattr(item, "quality", None)
            if quality is not None and quality_for_core(quality) is None and quality != UNKNOWN:
                out.append(_v("core.quality", f"{capability}: quality {quality!r} cannot be sent to Core"))
            observed = getattr(item, "observed_at", None)
            if observed is not None and not str(observed).endswith(("Z", "+00:00")):
                out.append(_v("core.timestamp", f"{capability}: observed_at is not UTC"))
    return out


# ------------------------------------------------------------------------------------------ ingest 1.0 batch conformance
_UTC_Z = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?Z")
_ENVELOPE_KEYS = ("contract_version", "batch_id", "sent_at", "source", "building_code", "delivery_mode", "records")
_RECORD_FIELDS: Mapping[str, frozenset] = {
    "telemetry": frozenset({"record_type", "asset", "observed_at", "source_metadata", "metric_code", "value", "unit", "quality"}),
    "event": frozenset({"record_type", "asset", "observed_at", "source_metadata", "source_event_id", "event_type", "severity", "details"})}
MAX_BATCH_RECORDS = 5000   # Core ingestion 1.0 limit
MAX_OPAQUE_BYTES = 8192    # Core: source_metadata and details, measured as compact UTF-8 JSON
_ASSET_CODE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")   # Core ASSET_CODE (fullmatch)


def _opaque_violations(where: str, label: str, value: Any, rule: str) -> list[Violation]:
    """Core ``_opaque``: an object, and at most 8 KiB as ``json.dumps(v, ensure_ascii=False, separators=(",", ":"))`` in UTF-8."""
    if not isinstance(value, Mapping):
        return [_v(rule, f"{where}: {label} must be an object")]
    try:
        size = len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    except (TypeError, ValueError):
        return [_v(rule, f"{where}: {label} is not serialisable as JSON")]
    return [_v(rule, f"{where}: {label} exceeds {MAX_OPAQUE_BYTES} bytes")] if size > MAX_OPAQUE_BYTES else []


def check_ingest_batch(batch: Any) -> list[Violation]:
    """Offline mirror of the SHAPE rules Core ingestion 1.0 applies to a batch a connector would send (it changes nothing in Core).

    Stricter than Core where Core would be lenient in a way that hides data loss: ``quality`` must be explicit on telemetry (Core
    reads an omitted quality as GOOD), unknown fields are violations (Core only warns), and ``state`` records are not produced.
    Opaque objects (``source_metadata``, ``details``) and the asset key set follow Core's own rules exactly.
    Registry-dependent checks (metric/unit/event type per system) need Core's database and are not done here.
    """
    out: list[Violation] = []
    if not isinstance(batch, Mapping):
        return [_v("batch.type", "a batch must be an object")]
    if tuple(batch) != _ENVELOPE_KEYS:
        out.append(_v("batch.keys", f"envelope keys must be exactly {list(_ENVELOPE_KEYS)} in order"))
    if batch.get("contract_version") != "1.0":
        out.append(_v("batch.contract_version", "contract_version must be 1.0"))
    if batch.get("delivery_mode") not in ("LIVE", "BACKFILL"):
        out.append(_v("batch.delivery_mode", "delivery_mode must be LIVE or BACKFILL"))
    if not isinstance(batch.get("batch_id"), str) or not re.fullmatch(r"[0-9a-fA-F]{8}-([0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}", batch["batch_id"]):
        out.append(_v("batch.batch_id", "batch_id must be a UUID"))
    if not isinstance(batch.get("sent_at"), str) or not _UTC_Z.fullmatch(batch["sent_at"]):
        out.append(_v("batch.sent_at", "sent_at must be RFC 3339 UTC with a trailing Z"))
    source = batch.get("source")
    if not isinstance(source, Mapping) or not isinstance(source.get("source_code"), str) or not source.get("source_code"):
        out.append(_v("batch.source", "source.source_code must be a non-empty string"))
    if not isinstance(batch.get("building_code"), str) or not batch.get("building_code"):
        out.append(_v("batch.building_code", "building_code must be a non-empty string"))
    records = batch.get("records")
    if not isinstance(records, list) or len(records) > MAX_BATCH_RECORDS:
        out.append(_v("batch.records", f"records must be a list of at most {MAX_BATCH_RECORDS}"))
        return out
    for index, record in enumerate(records):
        where = f"records[{index}]"
        kind = record.get("record_type") if isinstance(record, Mapping) else None
        if kind not in _RECORD_FIELDS:
            out.append(_v("record.type", f"{where}: record_type must be telemetry or event"))
            continue
        extra = sorted(set(record) - _RECORD_FIELDS[kind])
        if extra:
            out.append(_v("record.fields", f"{where}: unknown fields {extra}"))
        asset = record.get("asset")
        if not isinstance(asset, Mapping) or set(asset) not in ({"asset_code"}, {"external_id"}):
            out.append(_v("record.asset", f"{where}: asset must contain exactly one of asset_code or external_id"))
        elif "asset_code" in asset:
            if not isinstance(asset["asset_code"], str) or not _ASSET_CODE.fullmatch(asset["asset_code"]):
                out.append(_v("record.asset", f"{where}: asset_code has an invalid format"))
        elif not isinstance(asset["external_id"], str) or not 1 <= len(asset["external_id"]) <= MAX_ID:
            out.append(_v("record.asset", f"{where}: asset.external_id must be 1..{MAX_ID} characters"))
        if not isinstance(record.get("observed_at"), str) or not _UTC_Z.fullmatch(record["observed_at"]):
            out.append(_v("record.observed_at", f"{where}: observed_at must be present, RFC 3339 UTC with a trailing Z"))
        # Core accepts an omitted source_metadata; a connector here must send it (provenance), so presence is stricter than Core.
        out.extend(_opaque_violations(where, "source_metadata", record.get("source_metadata"), "record.source_metadata"))
        if kind == "telemetry":
            value = record.get("value")
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                out.append(_v("record.value", f"{where}: value must be a finite number"))
            if not isinstance(record.get("metric_code"), str) or not isinstance(record.get("unit"), str):
                out.append(_v("record.metric", f"{where}: metric_code and unit must be strings"))
            if record.get("quality") not in CORE_QUALITIES_SET:
                out.append(_v("record.quality", f"{where}: quality must be explicit GOOD, UNCERTAIN or BAD (never omitted, never UNKNOWN)"))
        else:
            event_id = record.get("source_event_id")
            if not isinstance(event_id, str) or not 1 <= len(event_id) <= MAX_ID:
                out.append(_v("record.event_id", f"{where}: source_event_id must be 1..{MAX_ID} characters"))
            if record.get("details") is not None:      # Core: details is optional (None = {}), but when present an object <= 8 KiB
                out.extend(_opaque_violations(where, "details", record["details"], "record.details"))
            if not isinstance(record.get("event_type"), str):
                out.append(_v("record.event_type", f"{where}: event_type must be a string"))
            if record.get("severity") not in ("INFO", "WARNING", "CRITICAL"):
                out.append(_v("record.severity", f"{where}: severity must be INFO, WARNING or CRITICAL"))
    return out


# ------------------------------------------------------------------------------------------------------------ orchestration
def run_conformance(adapter: object, manifest: ConnectorManifest, descriptor: AdapterDescriptor, *,
                    probes: Mapping[str, Callable[[], object]],
                    error_cases: Mapping[str, tuple[BaseException, ErrorCategory]] | None = None,
                    unsupported_probes: Mapping[str, Callable[[], object]] | None = None,
                    secrets: Iterable[str] = (), read_only_allow: Iterable[str] = ()) -> ConformanceReport:
    report = ConformanceReport()

    def add(name: str, found: list[Violation]) -> None:
        report.checked.append(name)
        report.violations.extend(found)

    add("manifest_and_descriptor", check_manifest_and_descriptor(manifest, descriptor))
    add("capabilities_implemented", check_capabilities_implemented(adapter, descriptor))
    add("unsupported_behavior", check_unsupported_behavior(adapter, descriptor, unsupported_probes))
    add("read_only", check_read_only(adapter, descriptor, read_only_allow))
    typed, returned = check_typed_responses(descriptor, probes)
    add("typed_responses", typed)
    add("error_classification", check_error_classification(error_cases or {}, secrets=secrets))
    add("timestamp_quality_honesty", check_timestamp_and_quality_honesty(descriptor, returned))
    add("core_compatibility", check_core_compatibility(returned))
    return report


def assert_conforms(*args: Any, **kwargs: Any) -> ConformanceReport:
    report = run_conformance(*args, **kwargs)
    if not report.ok:
        raise AssertionError("adapter does not conform:\n" + "\n".join(f"  {v}" for v in report.violations))
    return report
