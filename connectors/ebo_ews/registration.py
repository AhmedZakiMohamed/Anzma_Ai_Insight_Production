"""Registers the EBO EWS adapter with the universal runtime. Adapter-side only.

Without sync settings an instance is monitored: connection test and health (read-only ``GetWebServiceInformation``); it never schedules a
sync. Setting ``mapping_path`` turns on a scheduled, read-only current-value sync (``GetValues``), and then ``origin`` and ``source_code``
are required too: the Site Mapping must be approved (digest-bound, by its sole approver) and must declare that same origin and source
code, so lab and live mappings never cross. Nothing is sent to Core for a reading that has no source timestamp or no explicit quality
rule: those are dropped and counted, never defaulted.

Adding ``history_recovery_path`` and ``history_recovery_sha256`` (together) selects the HISTORY sync instead (owner decision 2026-12-14:
``GetHistory`` is the timestamp source, because ``GetValues`` items carried no ``TimeStamp``): each run reads one one-hour window of ONE
bound history item (H -> V from a hash-pinned recovery file) and delivers its rows as BACKFILL. The two modes are exclusive: a history
instance never sends ``GetValues``. ``client_factory`` lets a test supply a client; production uses the real read-only EWS client, enabled
for exactly the one operation the configured mode needs.
"""
from __future__ import annotations

import re
from collections import Counter
from urllib.parse import urlsplit
from datetime import timezone
from pathlib import Path
from typing import Any, Callable, Mapping

from connectors.engine.acceptance import deliver_batches
from connectors.engine.errors import ConnectorError
from connectors.runtime.lifecycle import RunContext, SyncOutcome
from connectors.runtime.registry import AdapterRegistration, ConnectionProbeSpec, NetworkTarget
from connectors.sdk import ConnectorFailure, ErrorCategory, load_descriptor, load_manifest
from connectors.sdk.inventory_v11 import EVIDENCE_ORIGINS

from .batch import build_batches
from .client import ZeepEwsClient
from .config import ConfigError, EboConfig
from .connector import EboEwsConnector
from .history_recover import load_binding
from .live import MAX_POINTS
from .mapping import load_mapping
from .normalize import normalize_values
from .ops_request import build_history_request
from .pipeline import PipelineError, process_history

_DIR = Path(__file__).parent
CONFIG_KEYS = ("verify_tls", "ca_file", "root_id", "container_batch", "max_nodes", "max_depth", "request_delay", "timeout")
SYNC_KEYS = ("mapping_path", "origin", "source_code")
HISTORY_KEYS = ("history_recovery_path", "history_recovery_sha256")
OPTIONAL = CONFIG_KEYS + SYNC_KEYS + HISTORY_KEYS
_SHA256 = re.compile(r"[0-9a-f]{64}")


def _config(settings: Mapping[str, Any], secrets: Mapping[str, str]) -> EboConfig:
    extra = {k: settings[k] for k in CONFIG_KEYS if k in settings}
    return EboConfig(base_url=str(settings["base_url"]), user=str(settings["user"]), password=secrets["password"], **extra)


def _validate(settings: Mapping[str, Any]) -> None:
    try:
        _config(settings, {"password": "-"})          # shape and bounds only; no connection, no real credential
    except (ConfigError, TypeError) as exc:
        raise ValueError(f"invalid EBO settings: {type(exc).__name__}") from None
    given = [k for k in SYNC_KEYS if k in settings]
    if given and len(given) != len(SYNC_KEYS):
        raise ValueError("mapping_path, origin and source_code must be given together")
    if given:
        for key in SYNC_KEYS:
            if not isinstance(settings[key], str) or not settings[key].strip():
                raise ValueError(f"{key} must be a non-empty string")
        if settings["origin"] not in EVIDENCE_ORIGINS:
            raise ValueError("origin is not a recognised evidence origin")
    history = [k for k in HISTORY_KEYS if k in settings]
    if history and len(history) != len(HISTORY_KEYS):
        raise ValueError("history_recovery_path and history_recovery_sha256 must be given together")
    if history:
        if not given:
            raise ValueError("a history sync also needs mapping_path, origin and source_code")
        if not isinstance(settings["history_recovery_path"], str) or not settings["history_recovery_path"].strip():
            raise ValueError("history_recovery_path must be a non-empty string")
        if not isinstance(settings["history_recovery_sha256"], str) or not _SHA256.fullmatch(settings["history_recovery_sha256"]):
            raise ValueError("history_recovery_sha256 must be 64 lowercase hex characters")


def _probe_targets(settings: Mapping[str, Any]) -> tuple[NetworkTarget, ...]:
    parts = urlsplit(str(settings["base_url"]))
    tls = parts.scheme == "https"
    ca = settings.get("ca_file")
    return (NetworkTarget(str(parts.hostname), parts.port or (443 if tls else 80), "tcp", tls, str(ca) if ca else None,
                          settings.get("verify_tls", True) is not False),)


def _probe_bounded(settings: Mapping[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in settings.items() if k in ("base_url", "user", "verify_tls", "ca_file", "timeout")}   # no sync, history or mapping key
    out["timeout"] = min(float(out.get("timeout", 10.0)), 10.0)
    return out


PROBE = ConnectionProbeSpec(_probe_targets, _probe_bounded, True, "GetWebServiceInformation (read-only)")


def registration(client_factory: Callable[[EboConfig], Any] | None = None) -> AdapterRegistration:
    def build(settings: Mapping[str, Any], secrets: Mapping[str, str]) -> EboEwsConnector:
        config = _config(settings, secrets)
        if client_factory:
            client = client_factory(config)
        elif "history_recovery_path" in settings:    # a history sync: the ONE extra operation enabled is GetHistory
            client = ZeepEwsClient(config, extra_operations=frozenset({"GetHistory"}))
        elif "mapping_path" in settings:             # a values sync: the ONE extra operation enabled is GetValues
            client = ZeepEwsClient(config, extra_operations=frozenset({"GetValues"}))
        else:
            client = None
        return EboEwsConnector(config, client)

    def build_sync(connector: EboEwsConnector, settings: Mapping[str, Any]):
        if "mapping_path" not in settings:
            return None
        mapping = load_mapping(Path(str(settings["mapping_path"])))       # a draft, stale or malformed mapping fails here
        mapping.require_approved()
        mapping.require_origin(str(settings["origin"]), str(settings["source_code"]))
        if "history_recovery_path" in settings:
            return _history_job(connector, settings, mapping)
        ids = tuple(p.point_external_id for p in mapping.points)
        if not ids:
            raise ValueError("the approved mapping lists no points")
        if len(ids) > MAX_POINTS:
            raise ValueError(f"the mapping lists more than {MAX_POINTS} points")

        def job(ctx: RunContext) -> SyncOutcome:
            if ctx.sink is None:
                raise ConnectorError("no Core connection is configured for this runtime")
            now = ctx.now.astimezone(timezone.utc)
            read = connector.read_values(ids, cancelled=ctx.cancelled)
            norm = normalize_values(read.readings, mapping, retrieved_at=now)
            batches = build_batches(norm.records, mapping, delivery_mode="LIVE", sent_at=now) if norm.records else []
            sent = deliver_batches(ctx.sink, batches)
            problems = Counter({reason: n for reason, n in (*read.failed.items(), *norm.dropped.items()) if n})
            problems.update({f"ebo_{code.lower()}": n for code, n in read.id_errors.items() if n})
            detail = (f"requested={read.requested} read={len(read.readings)} mapped={len(norm.records)} "
                      f"problems={dict(sorted(problems.items()))}")
            return SyncOutcome(not problems and len(read.readings) == len(ids), sent, detail)
        return job

    def _history_job(connector: EboEwsConnector, settings: Mapping[str, Any], mapping):
        origin, source_code = str(settings["origin"]), str(settings["source_code"])
        binding = load_binding(Path(str(settings["history_recovery_path"])), origin=origin, source_code=source_code,
                               expected_sha256=str(settings["history_recovery_sha256"]))      # hashed before parsed; refused if edited
        if mapping.point(binding.value_item_id) is None:
            raise ValueError("the approved mapping does not list the recovered value item")

        def job(ctx: RunContext) -> SyncOutcome:
            if ctx.sink is None:
                raise ConnectorError("no Core connection is configured for this runtime")
            now = ctx.now.astimezone(timezone.utc)
            request = build_history_request(binding.history_id, now)[0]            # one id, a one-hour window ending five minutes ago
            response = connector.read_history(request, cancelled=ctx.cancelled)
            if response is None:
                return SyncOutcome(False, 0, "cancelled before the request was sent")
            try:
                result = process_history(response, mapping, requested_id=binding.history_id, origin=origin, source_code=source_code,
                                         retrieved_at=now, sent_at=now, delivery_mode="BACKFILL", binding=binding,
                                         requested_window=(request.window_start, request.window_end))
            except PipelineError:
                # The reply is not for the bound item, or not in the verified shape. Nothing is paired or guessed; the operator must look.
                raise ConnectorFailure(ErrorCategory.PROTOCOL, "the history reply does not match the bound item or the verified shape",
                                       retryable=False) from None
            sent = deliver_batches(ctx.sink, result.batches)
            evidence = result.evidence
            problems = {reason: n for reason, n in sorted(result.dropped.items()) if n}
            detail = (f"read={evidence.records_read} mapped={evidence.records_mapped} all_pages={evidence.all_pages_retrieved} "
                      f"pagination_contradiction={evidence.pagination_contradiction} problems={problems}")
            return SyncOutcome(evidence.all_pages_retrieved and not problems, sent, detail)
        return job

    manifest = load_manifest(_DIR / "manifest.json")
    return AdapterRegistration(manifest, load_descriptor(_DIR / "descriptor.json", manifest), build, build_sync,
                               optional_settings=OPTIONAL, validate_settings=_validate, probe=PROBE)
