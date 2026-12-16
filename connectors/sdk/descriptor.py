"""Adapter descriptor ``adapter-descriptor/1.0`` (additive; ``connector-manifest/1.0`` is unchanged).

The manifest says what a connector is; the descriptor says what an adapter honestly can and cannot do. It lives beside the
manifest as ``descriptor.json`` and is validated against it. Unknown is a first-class answer: a source that may or may not supply
timestamps or quality declares ``unknown``, and nothing downstream reconstructs the missing value.

Manifest version strategy: ``connector-manifest/1.0`` stays strict and unchanged (old manifests load exactly as before). Anything
new goes in a descriptor, whose own ``descriptor_contract`` is versioned; a future manifest change must raise the manifest
minor version and keep 1.0 readable.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from .capabilities import (COLLECTION_MODES, EVENTS_SUBSCRIPTION, READING_CAPABILITIES, canonical_capability,
                           manifest_capabilities)
from .contracts import ConnectorManifest

DESCRIPTOR_CONTRACT = "adapter-descriptor/1.0"
AVAILABILITY = ("provided", "unavailable", "unknown")
# availability -> the sources that are consistent with it. An adapter's own clock is NOT a valid source for an observation time.
TIMESTAMP_SOURCES = {"provided": ("source_system",), "unavailable": ("none",), "unknown": ("unknown",)}
QUALITY_SOURCES = {"provided": ("source_system", "adapter_rule"), "unavailable": ("none",), "unknown": ("unknown",)}
_CONFIG_NAME = re.compile(r"[a-z][a-z0-9_]{0,63}")
_TOP = {"descriptor_contract", "adapter_id", "adapter_version", "capabilities", "collection_modes", "timestamps", "quality",
        "max_batch_size", "operation_policy", "required_config"}


class DescriptorError(ValueError):
    pass


def _fail(message: str) -> None:
    raise DescriptorError(message)


@dataclass(frozen=True)
class CapabilityDeclaration:
    name: str
    limitations: tuple[str, ...] = ()


@dataclass(frozen=True)
class Provenance:
    availability: str
    source: str


@dataclass(frozen=True)
class ConfigField:
    name: str
    secret: bool


@dataclass(frozen=True)
class AdapterDescriptor:
    adapter_id: str
    adapter_version: str
    capabilities: tuple[CapabilityDeclaration, ...]
    collection_modes: tuple[str, ...]
    timestamps: Provenance
    quality: Provenance
    max_batch_size: int | None           # None: the adapter declares no batch limit
    required_config: tuple[ConfigField, ...]
    operation_policy: str = "read_only"

    @property
    def capability_names(self) -> tuple[str, ...]:
        return tuple(c.name for c in self.capabilities)

    @property
    def read_only(self) -> bool:
        return self.operation_policy == "read_only"

    @classmethod
    def from_mapping(cls, doc: Any) -> "AdapterDescriptor":
        if not isinstance(doc, Mapping):
            _fail("descriptor must be an object")
        if set(doc) != _TOP:
            _fail(f"descriptor fields mismatch; missing={sorted(_TOP - set(doc))}, extra={sorted(set(doc) - _TOP)}")
        if doc["descriptor_contract"] != DESCRIPTOR_CONTRACT:
            _fail(f"descriptor_contract must be {DESCRIPTOR_CONTRACT}")
        for name in ("adapter_id", "adapter_version"):
            if not isinstance(doc[name], str) or not doc[name].strip():
                _fail(f"{name} must be a non-empty string")
        if doc["operation_policy"] != "read_only":
            _fail("operation_policy must be read_only: no write or control operation is supported")
        caps = doc["capabilities"]
        if not isinstance(caps, list):
            _fail("capabilities must be an array")
        declared = []
        for raw in caps:
            if not isinstance(raw, Mapping) or set(raw) != {"name", "limitations"}:
                _fail("each capability must be an object with exactly name and limitations")
            try:
                name = canonical_capability(raw["name"])
            except ValueError as exc:
                raise DescriptorError(str(exc)) from None
            if raw["name"] != name:
                _fail("a descriptor uses the canonical capability names (no legacy alias)")
            lims = raw["limitations"]
            if not isinstance(lims, list) or any(not isinstance(x, str) or not x.strip() for x in lims):
                _fail("limitations must be an array of non-empty strings")
            declared.append(CapabilityDeclaration(name, tuple(lims)))
        if len({c.name for c in declared}) != len(declared):
            _fail("capabilities must not contain duplicates")
        modes = doc["collection_modes"]
        if not isinstance(modes, list) or any(m not in COLLECTION_MODES for m in modes) or len(set(modes)) != len(modes):
            _fail(f"collection_modes must be unique values of {', '.join(COLLECTION_MODES)}")
        batch = doc["max_batch_size"]
        if batch is not None and (isinstance(batch, bool) or not isinstance(batch, int) or batch < 1):
            _fail("max_batch_size must be a positive integer or null (no limit declared)")
        provenance = []
        for field_name, table in (("timestamps", TIMESTAMP_SOURCES), ("quality", QUALITY_SOURCES)):
            raw = doc[field_name]
            if not isinstance(raw, Mapping) or set(raw) != {"availability", "source"}:
                _fail(f"{field_name} must be an object with exactly availability and source")
            if raw["availability"] not in AVAILABILITY:
                _fail(f"{field_name}.availability must be one of {', '.join(AVAILABILITY)}")
            if raw["source"] not in table[raw["availability"]]:
                _fail(f"{field_name}.source {raw['source']!r} is not consistent with availability {raw['availability']!r}")
            provenance.append(Provenance(raw["availability"], raw["source"]))
        config = doc["required_config"]
        if not isinstance(config, list):
            _fail("required_config must be an array")
        fields = []
        for raw in config:
            if (not isinstance(raw, Mapping) or set(raw) != {"name", "secret"} or not isinstance(raw["name"], str)
                    or not _CONFIG_NAME.fullmatch(raw["name"]) or not isinstance(raw["secret"], bool)):
                _fail("each required_config entry must be {name: snake_case string, secret: boolean}")
            fields.append(ConfigField(raw["name"], raw["secret"]))
        if len({f.name for f in fields}) != len(fields):
            _fail("required_config must not contain duplicates")
        descriptor = cls(doc["adapter_id"], doc["adapter_version"], tuple(declared), tuple(modes), provenance[0], provenance[1],
                         batch, tuple(fields))
        names = set(descriptor.capability_names)
        if EVENTS_SUBSCRIPTION in names and "subscription" not in modes:
            _fail("events.subscription requires the subscription collection mode")
        if names - {EVENTS_SUBSCRIPTION} and "poll" not in modes and "push" not in modes:
            _fail("a pull capability requires the poll collection mode")
        if names & READING_CAPABILITIES and descriptor.timestamps.availability != "provided":
            _fail("a capability that returns readings needs source timestamps; none are declared as provided")
        return descriptor

    def check_against(self, manifest: ConnectorManifest) -> None:
        """Identity must match, and every capability the manifest declares must be declared here (extras are allowed: manifest 1.0
        cannot express some of them, such as ``discovery.points``)."""
        if self.adapter_id != manifest.id or self.adapter_version != manifest.version:
            _fail("descriptor adapter_id/adapter_version differ from the manifest's id/version")
        missing = set(manifest_capabilities(manifest)) - set(self.capability_names)
        if missing:
            _fail(f"the manifest declares capabilities the descriptor does not: {sorted(missing)}")


def load_descriptor(path: str | Path, manifest: ConnectorManifest | None = None) -> AdapterDescriptor:
    """Read and validate a ``descriptor.json``; with ``manifest`` also check it against that manifest."""
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise DescriptorError(f"could not read adapter descriptor: {type(exc).__name__}") from None
    descriptor = AdapterDescriptor.from_mapping(doc)
    if manifest is not None:
        descriptor.check_against(manifest)
    return descriptor
