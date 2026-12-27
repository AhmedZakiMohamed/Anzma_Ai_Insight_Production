"""Connector registry: adapters are registered EXPLICITLY, from an SDK manifest + descriptor, and discovered from those.

No adapter is named here. Registration is the only step needed to add a protocol: a registration carries the adapter's
validated manifest/descriptor, a ``build`` function, and (optionally) a sync job factory. Nothing is imported by string, loaded
from a path chosen at run time or executed from configuration: the code that is registered is the code the operator imported.
"""
from __future__ import annotations

import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

from connectors.sdk import AdapterDescriptor, ConnectorManifest, DescriptorError, load_descriptor, load_manifest

SETTING_NAME = re.compile(r"[a-z][a-z0-9_]{0,63}")
# Names that suggest a credential. A setting may never carry one: secrets travel only as references (see config.py).
SENSITIVE_NAME = re.compile(r"pass(word|wd)?|secret|token|authorization|api[_-]?key|credential|cookie|bearer|private", re.I)

Build = Callable[..., Any]        # (settings, resolved secrets) -> connector; with instance_aware=True also ``instance_id=`` (keyword)
BuildSync = Callable[[Any, Mapping[str, Any]], Callable[..., Any] | None]  # (connector, settings) -> job(RunContext) | None
ValidateSettings = Callable[[Mapping[str, Any]], None]               # raises ValueError for an inconsistent combination


class RegistryError(ValueError):
    pass


@dataclass(frozen=True)
class NetworkTarget:
    """One network destination an adapter would contact for ``settings``. Declared by the adapter, used by the runtime's connection test
    to check the destination policy and to probe DNS, TCP and TLS before the adapter's own connector is asked anything."""
    host: str
    port: int
    transport: str = "tcp"          # "tcp" or "udp"
    tls: bool = False
    ca_file: str | None = None      # path the runtime resolved from a CA file NAME (see connection_test); None = the system trust store
    verify: bool = True             # False only when the settings explicitly turn certificate verification off (reported as a warning)


@dataclass(frozen=True)
class ConnectionProbeSpec:
    """Opt-in description of how an adapter's connection is tested without a configured instance (the guided connection check).

    ``targets(settings)`` names every destination; ``bounded(settings)`` returns the settings with timeouts and retries capped for a
    single bounded probe; ``uses_credentials`` says whether an authentication stage applies; ``service_label`` is the human name of the
    read-only call ``connector.test_connection()`` makes. Nothing here connects: it is pure."""
    targets: Callable[[Mapping[str, Any]], tuple[NetworkTarget, ...]]
    bounded: Callable[[Mapping[str, Any]], dict[str, Any]]
    uses_credentials: bool
    service_label: str


class UnknownAdapter(RegistryError):
    pass


@dataclass(frozen=True)
class AdapterRegistration:
    manifest: ConnectorManifest
    descriptor: AdapterDescriptor
    build: Build
    build_sync: BuildSync | None = None
    optional_settings: tuple[str, ...] = ()
    validate_settings: ValidateSettings | None = None
    # Opt-in: when True the runtime calls ``build(settings, secrets, instance_id=<this instance's id>)``. Default False: ``build`` keeps its two
    # arguments and never sees the id. The id is the validated, runtime-unique instance id (not a setting, not a secret).
    instance_aware: bool = False
    # Default True: the runtime puts a durable outbox between this adapter and Core. False only for an adapter that keeps its own (Reference REST).
    durable_outbox: bool = True
    # True for an adapter whose source is made-up data: its discovery is always marked as test data, whatever the instance says.
    synthetic: bool = False
    # Opt-in: how a connection test reaches this adapter. None = the adapter cannot be tested without a configured instance.
    probe: ConnectionProbeSpec | None = None

    def __post_init__(self) -> None:
        try:
            self.descriptor.check_against(self.manifest)
        except DescriptorError as exc:
            raise RegistryError(f"descriptor does not match manifest: {exc}") from None
        if not self.descriptor.read_only:
            raise RegistryError("only read_only adapters can be registered")
        if not isinstance(self.instance_aware, bool):
            raise RegistryError("instance_aware must be true or false")
        if not callable(self.build) or (self.build_sync is not None and not callable(self.build_sync)):
            raise RegistryError("build and build_sync must be callable")
        required = {f.name for f in self.descriptor.required_config}
        for name in self.optional_settings:
            if not isinstance(name, str) or not SETTING_NAME.fullmatch(name):
                raise RegistryError("optional_settings must be snake_case names")
            if name in required:
                raise RegistryError(f"optional setting {name!r} is also required")
            if SENSITIVE_NAME.search(name):
                raise RegistryError(f"optional setting {name!r} looks like a credential; declare it secret in the descriptor")
        if len(set(self.optional_settings)) != len(self.optional_settings):
            raise RegistryError("optional_settings must not contain duplicates")

    @property
    def adapter_id(self) -> str:
        return self.manifest.id

    @property
    def supports_sync(self) -> bool:
        return self.build_sync is not None

    @classmethod
    def from_files(cls, directory: str | Path, *, build: Build, **kwargs: Any) -> "AdapterRegistration":
        """Load ``manifest.json`` and ``descriptor.json`` from an adapter directory (both strictly validated)."""
        directory = Path(directory)
        try:
            manifest = load_manifest(directory / "manifest.json")
            descriptor = load_descriptor(directory / "descriptor.json", manifest)
        except (ValueError, DescriptorError) as exc:
            raise RegistryError(f"adapter files are invalid: {exc}") from None
        return cls(manifest, descriptor, build, **kwargs)


class ConnectorRegistry:
    def __init__(self) -> None:
        self._items: dict[str, AdapterRegistration] = {}
        self._lock = threading.Lock()

    def register(self, registration: AdapterRegistration) -> None:
        if not isinstance(registration, AdapterRegistration):
            raise RegistryError("register() takes an AdapterRegistration")
        with self._lock:
            if registration.adapter_id in self._items:
                raise RegistryError(f"adapter {registration.adapter_id!r} is already registered")
            self._items[registration.adapter_id] = registration

    def get(self, adapter_id: str) -> AdapterRegistration:
        with self._lock:
            try:
                return self._items[adapter_id]
            except KeyError:
                raise UnknownAdapter(f"adapter {adapter_id!r} is not registered") from None

    def __contains__(self, adapter_id: object) -> bool:
        with self._lock:
            return adapter_id in self._items

    def adapter_ids(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(sorted(self._items))

    def describe(self) -> list[dict[str, Any]]:
        """Discovery view built only from manifests and descriptors (no secrets, no adapter code is called)."""
        with self._lock:
            items = [self._items[k] for k in sorted(self._items)]
        return [{"adapter_id": r.adapter_id, "version": r.manifest.version, "vendor": r.manifest.vendor,
                 "capabilities": list(r.descriptor.capability_names), "collection_modes": list(r.descriptor.collection_modes),
                 "operation_policy": r.descriptor.operation_policy, "supports_sync": r.supports_sync,
                 "required_config": [{"name": f.name, "secret": f.secret} for f in r.descriptor.required_config],
                 "optional_settings": list(r.optional_settings)} for r in items]
