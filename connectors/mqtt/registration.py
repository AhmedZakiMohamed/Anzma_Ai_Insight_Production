"""Registers the MQTT adapter with the universal runtime. Adapter-side only: the runtime has no MQTT branch.

Settings: ``broker`` (host[:port]) and ``username`` (required); ``tls`` (default true: certificate and host name verified, optional
``ca_file``; ``tls=false`` also needs ``allow_cleartext=true`` and a non-public broker), ``listen_seconds``, ``timeout_seconds``,
``keepalive_seconds``, ``max_messages``, ``client_id`` (default derived from the runtime's instance id, broker and username) and ``mapping_path``. The ``password`` is a secret
reference. With ``topic_layout`` (e.g. ``site/{floor_number}/{room}/{system}/{device}/{point}``; optional ``discover_seconds``, default 60,
1 to 300) the instance can be discovered. With ``mapping_path`` (an APPROVED mqtt site mapping) the instance subscribes to exactly the mapped topics on its interval and
delivers through the runtime's sink using the shared engine; without it the instance is monitored only (connect/auth health).
"""
from __future__ import annotations

from datetime import timezone
from pathlib import Path
from typing import Any, Callable, Mapping

from connectors.engine.acceptance import deliver_batches
from connectors.engine.batch import build_batches
from connectors.engine.errors import ConnectorError
from connectors.engine.telemetry import normalize_readings
from connectors.runtime.lifecycle import RunContext, SyncOutcome
from connectors.runtime.registry import AdapterRegistration, ConnectionProbeSpec, NetworkTarget
from connectors.sdk import ConnectorFailure, ErrorCategory, load_descriptor, load_manifest

from .config import MqttConfig
from .connector import MqttConnector
from .mapping import load_mapping
from .transport import Transport

_DIR = Path(__file__).parent
OPTIONAL = ("tls", "allow_cleartext", "ca_file", "listen_seconds", "timeout_seconds", "max_messages", "client_id", "keepalive_seconds",
            "mapping_path", "topic_layout", "discover_seconds")


def _validate(settings: Mapping[str, Any]) -> None:
    MqttConfig.from_settings(settings)       # shape and bounds only; nothing is contacted


def _probe_targets(settings: Mapping[str, Any]) -> tuple[NetworkTarget, ...]:
    config = MqttConfig.from_settings(settings, instance_id="connection-test")
    return (NetworkTarget(config.host, config.port, "tcp", config.tls, config.ca_file),)


def _probe_bounded(settings: Mapping[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in settings.items() if k in ("broker", "username", "tls", "allow_cleartext", "ca_file", "timeout_seconds",
                                                      "keepalive_seconds", "client_id")}   # never mapping_path or a listen window
    out["timeout_seconds"] = min(float(out.get("timeout_seconds", 5.0)), 10.0)
    return out


PROBE = ConnectionProbeSpec(_probe_targets, _probe_bounded, True, "MQTT CONNECT and PINGREQ")


def registration(transport_factory: Callable[[], Transport] | None = None) -> AdapterRegistration:
    """``transport_factory`` lets a test supply an in-process transport; production opens a real TCP/TLS connection."""
    def build(settings: Mapping[str, Any], secrets: Mapping[str, str], *, instance_id: str) -> MqttConnector:
        return MqttConnector(MqttConfig.from_settings(settings, instance_id=instance_id), secrets["password"], transport_factory)

    def build_sync(connector: MqttConnector, settings: Mapping[str, Any]):
        if "mapping_path" not in settings:
            return None
        mapping = load_mapping(Path(str(settings["mapping_path"])))       # a draft, stale or malformed mapping fails here
        mapping.require_approved()
        point_ids = tuple(p.point_external_id for p in mapping.points)

        def job(ctx: RunContext) -> SyncOutcome:
            if ctx.sink is None:
                raise ConnectorError("no Core connection is configured for this runtime")
            now = ctx.now.astimezone(timezone.utc)
            result = connector.read_points(point_ids, now)
            if not result.readings and result.failed.get("no_message") == len(point_ids):
                raise ConnectorFailure(ErrorCategory.TIMEOUT, "no mapped topic delivered a message in the listen window")
            norm = normalize_readings(result.readings, mapping, retrieved_at=now)
            batches = build_batches(norm.records, mapping, connector_id=connector.manifest.id,
                                    connector_version=connector.manifest.version, delivery_mode="LIVE", sent_at=now) if norm.records else []
            sent = deliver_batches(ctx.sink, batches)
            problems = dict(result.failed)
            for reason, n in norm.dropped.items():
                problems[reason] = problems.get(reason, 0) + n
            if result.truncated:
                problems["listen_truncated"] = 1
            detail = (f"read={len(result.readings)} mapped={len(norm.records)} problems={dict(sorted(problems.items()))} "
                      f"notes={dict(sorted(result.notes.items()))}")
            return SyncOutcome(not problems and len(result.readings) == len(point_ids), sent, detail)
        return job

    manifest = load_manifest(_DIR / "manifest.json")
    return AdapterRegistration(manifest, load_descriptor(_DIR / "descriptor.json", manifest), build, build_sync,
                               optional_settings=OPTIONAL, validate_settings=_validate, instance_aware=True, probe=PROBE)
