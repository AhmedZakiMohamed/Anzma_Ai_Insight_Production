"""Capability vocabulary (additive to ``contracts.py``).

A capability is a named, separately declarable read operation. Only a capability an adapter really implements may be declared;
a protocol that cannot discover, keep history, raise alarms or be subscribed simply does not declare it. Every capability here
is READ-ONLY: the vocabulary has no write or control capability, and none can be added without a separately approved design.

Manifest ``connector-manifest/1.0`` is unchanged and its capability strings stay valid. One legacy name predates this vocabulary
(``history.events``); it is an alias of ``events.history`` and is never rewritten in an existing manifest or on the wire.
"""
from __future__ import annotations

from typing import Mapping, Protocol, runtime_checkable

from .contracts import ConnectorManifest, TelemetryReading

DISCOVERY_ASSETS = "discovery.assets"
DISCOVERY_POINTS = "discovery.points"
DISCOVERY_RAW_TREE = "discovery.raw_tree"
TELEMETRY_CURRENT = "telemetry.current"
TELEMETRY_HISTORY = "telemetry.history"
EVENTS_HISTORY = "events.history"
EVENTS_SUBSCRIPTION = "events.subscription"
STATE_CURRENT = "state.current"

# capability -> the public method(s) an adapter must provide to declare it (and must not provide otherwise).
CAPABILITY_METHODS: Mapping[str, tuple[str, ...]] = {
    DISCOVERY_ASSETS: ("discover_assets",),
    DISCOVERY_POINTS: ("discover_points",),
    DISCOVERY_RAW_TREE: ("discover_nodes",),
    TELEMETRY_CURRENT: ("read_current",),
    TELEMETRY_HISTORY: ("read_telemetry",),
    EVENTS_HISTORY: ("read_events",),
    EVENTS_SUBSCRIPTION: ("subscribe_events",),
    STATE_CURRENT: ("read_current_state",),
}
CAPABILITIES = tuple(CAPABILITY_METHODS)
# Capabilities whose results carry readings, i.e. a source timestamp and a quality.
READING_CAPABILITIES = frozenset({TELEMETRY_CURRENT, TELEMETRY_HISTORY, EVENTS_HISTORY, EVENTS_SUBSCRIPTION, STATE_CURRENT})
# Names accepted in an existing manifest 1.0 but spelled differently from the vocabulary.
LEGACY_ALIASES: Mapping[str, str] = {"history.events": EVENTS_HISTORY}

COLLECTION_MODES = ("poll", "subscription", "push")


class UnknownCapability(ValueError):
    """A capability name outside the vocabulary (and not a legacy alias)."""


def canonical_capability(name: str) -> str:
    """The vocabulary name for ``name``; raises ``UnknownCapability`` for anything else."""
    canonical = LEGACY_ALIASES.get(name, name)
    if canonical not in CAPABILITY_METHODS:
        raise UnknownCapability(f"unknown capability {name!r}")
    return canonical


def manifest_capabilities(manifest: ConnectorManifest) -> tuple[str, ...]:
    """Validated, canonical capability names declared by a manifest (order kept). Raises on an unknown or aliased duplicate."""
    resolved = tuple(canonical_capability(name) for name in manifest.capabilities)
    if len(set(resolved)) != len(resolved):
        raise UnknownCapability("manifest declares the same capability twice (legacy alias and canonical name)")
    return resolved


def declared_names(manifest: ConnectorManifest) -> frozenset[str]:
    """The capability strings exactly as the manifest spells them, after validating them against the vocabulary.

    This is what Core shows for a connector: the declaration, not a hard-coded list, and unchanged on the wire for old manifests.
    """
    manifest_capabilities(manifest)
    return frozenset(manifest.capabilities)


@runtime_checkable
class CurrentTelemetryConnector(Protocol):
    """``telemetry.current``: the latest value of the named points, one reading per point the source answered for."""

    def read_current(self, point_external_ids: tuple[str, ...]) -> tuple[TelemetryReading, ...]: ...
