"""Registers BACnet/IP with the universal runtime. Adapter-side only: the runtime has no BACnet branch.

Settings: ``device_addresses`` (required, comma-separated host[:port]); optional ``timeout_seconds``, ``retries``, ``max_objects`` and
``mapping_path``. With ``mapping_path`` (an APPROVED bacnet-ip site mapping) the instance polls the mapped points on its interval and
delivers them to Core through the runtime's sink using the shared engine; without it the instance is monitored only (Who-Is health).
BACnet has no credentials, so the instance takes no secret reference.
"""
from __future__ import annotations

from datetime import timezone
from pathlib import Path
from typing import Any, Callable, Mapping

from connectors.engine.acceptance import deliver_batches
from connectors.engine.batch import build_batches
from connectors.engine.errors import ConnectorError
from connectors.engine.telemetry import SourceReading, normalize_readings
from connectors.runtime.lifecycle import RunContext, SyncOutcome
from connectors.runtime.registry import AdapterRegistration, ConnectionProbeSpec, NetworkTarget
from connectors.sdk import ConnectorFailure, ErrorCategory, load_descriptor, load_manifest

from .config import BacnetConfig
from .connector import BacnetIpConnector
from .mapping import load_mapping
from .transport import Transport

_DIR = Path(__file__).parent
OPTIONAL = ("timeout_seconds", "retries", "max_objects", "mapping_path")


def _validate(settings: Mapping[str, Any]) -> None:
    BacnetConfig.from_settings(settings)       # raises ValueError; shape and bounds only, nothing is contacted


def _probe_targets(settings: Mapping[str, Any]) -> tuple[NetworkTarget, ...]:
    return tuple(NetworkTarget(host, port, "udp") for host, port in BacnetConfig.from_settings(settings).devices)


def _probe_bounded(settings: Mapping[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in settings.items() if k in ("device_addresses", "timeout_seconds", "retries")}   # no mapping_path
    out["timeout_seconds"] = min(float(out.get("timeout_seconds", 3.0)), 5.0)
    out["retries"] = min(int(out.get("retries", 1)), 1)
    return out


PROBE = ConnectionProbeSpec(_probe_targets, _probe_bounded, False, "BACnet Who-Is / I-Am (unicast)")


def registration(transport_factory: Callable[[], Transport] | None = None) -> AdapterRegistration:
    """``transport_factory`` lets a test supply an in-process transport; production uses a real UDP socket."""
    def build(settings: Mapping[str, Any], secrets: Mapping[str, str]) -> BacnetIpConnector:
        return BacnetIpConnector(BacnetConfig.from_settings(settings), transport_factory() if transport_factory else None)

    def build_sync(connector: BacnetIpConnector, settings: Mapping[str, Any]):
        if "mapping_path" not in settings:
            return None
        mapping = load_mapping(Path(str(settings["mapping_path"])))       # a draft, stale or malformed mapping fails here
        mapping.require_approved()
        point_ids = tuple(p.point_external_id for p in mapping.points)

        def job(ctx: RunContext) -> SyncOutcome:
            if ctx.sink is None:
                raise ConnectorError("no Core connection is configured for this runtime")
            result = connector.read_points(point_ids)
            if not result.readings and result.failed.get("device_unreachable"):
                raise ConnectorFailure(ErrorCategory.TIMEOUT, "no device answered")
            now = ctx.now.astimezone(timezone.utc)
            norm = normalize_readings([SourceReading(r.point_id, r.value, r.state, r.sample_time) for r in result.readings],
                                      mapping, retrieved_at=now)
            batches = build_batches(norm.records, mapping, connector_id=connector.manifest.id,
                                    connector_version=connector.manifest.version, delivery_mode="LIVE", sent_at=now) if norm.records else []
            sent = deliver_batches(ctx.sink, batches)
            problems = dict(result.failed)
            for reason, n in norm.dropped.items():
                problems[reason] = problems.get(reason, 0) + n
            detail = f"read={len(result.readings)} mapped={len(norm.records)} problems={dict(sorted(problems.items()))}"
            return SyncOutcome(not problems and len(result.readings) == len(point_ids), sent, detail)
        return job

    manifest = load_manifest(_DIR / "manifest.json")
    return AdapterRegistration(manifest, load_descriptor(_DIR / "descriptor.json", manifest), build, build_sync,
                               optional_settings=OPTIONAL, validate_settings=_validate, probe=PROBE)
