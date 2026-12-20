"""Instance configuration: validated against the adapter descriptor, with credentials held apart from ordinary settings.

An instance's ``settings`` are non-secret scalars. Every credential is a ``secret_refs`` entry: a REFERENCE that a ``SecretStore``
resolves only when the instance is initialised. A secret value in ``settings`` is refused, and no repr, status or error shows one.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Any, Mapping, Protocol

from .outbox import validate_limits
from .registry import SENSITIVE_NAME, SETTING_NAME, AdapterRegistration

INSTANCE_ID = re.compile(r"[a-z0-9][a-z0-9_.-]{0,63}")
SOURCE_CODE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")     # the Core source code pattern (inventory snapshots name their source)
SECRET_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}")
MAX_SETTING_TEXT = 2048
MIN_INTERVAL, MAX_INTERVAL = 1.0, 86400.0


class ConfigurationError(ValueError):
    """Invalid instance configuration. Messages name fields, never values."""


class SecretStore(Protocol):
    def resolve(self, reference: str) -> str: ...


class InMemorySecretStore:
    def __init__(self, values: Mapping[str, str] | None = None):
        self._values = dict(values or {})

    def resolve(self, reference: str) -> str:
        try:
            return self._values[reference]
        except KeyError:
            raise ConfigurationError("a secret reference could not be resolved") from None

    def __repr__(self) -> str:
        return "InMemorySecretStore(...)"


class EnvSecretStore:
    """Resolves ``ref`` from the environment variable ``<prefix><REF upper-cased, non-alphanumerics as _>``."""

    def __init__(self, environ: Mapping[str, str] | None = None, prefix: str = "ANZMA_SECRET_"):
        self._env, self._prefix = (os.environ if environ is None else environ), prefix

    def resolve(self, reference: str) -> str:
        value = self._env.get(self._prefix + re.sub(r"[^A-Za-z0-9]", "_", reference).upper(), "")
        if not value:
            raise ConfigurationError("a secret reference could not be resolved")
        return value

    def __repr__(self) -> str:
        return "EnvSecretStore(...)"


@dataclass(frozen=True)
class InstanceConfig:
    instance_id: str
    adapter_id: str
    settings: Mapping[str, Any] = field(default_factory=dict)
    secret_refs: Mapping[str, str] = field(default_factory=dict)
    interval_seconds: float = 300.0
    max_consecutive_failures: int = 5
    outbox_max_hours: float = 72.0        # durable outbox limits (owner-approved defaults), per instance
    outbox_max_bytes: int = 1 << 30
    core_key_ref: str = ""      # optional: reference of THIS instance's Core ingestion key (a Core key belongs to one source); empty = the runtime's default key
    source_code: str = ""       # optional: the Core source this instance feeds; a discovery snapshot names it (empty = discovery refused)
    simulator: bool = False     # explicit flag (owner O3): a simulator-backed instance never states live_customer_site

    def __repr__(self) -> str:   # settings are non-secret, but a repr is never the place to find out
        return f"InstanceConfig(instance_id={self.instance_id!r}, adapter_id={self.adapter_id!r})"


def validate_instance_config(config: InstanceConfig, registration: AdapterRegistration) -> None:
    """Raise ``ConfigurationError`` unless ``config`` fits the adapter's descriptor. Pure: no secret is resolved here."""
    if not isinstance(config.instance_id, str) or not INSTANCE_ID.fullmatch(config.instance_id):
        raise ConfigurationError("instance_id must be a lowercase stable identifier")
    if config.adapter_id != registration.adapter_id:
        raise ConfigurationError("instance adapter_id does not match the registration")
    if (isinstance(config.interval_seconds, bool) or not isinstance(config.interval_seconds, (int, float))
            or not MIN_INTERVAL <= config.interval_seconds <= MAX_INTERVAL):
        raise ConfigurationError(f"interval_seconds must be between {MIN_INTERVAL:g} and {MAX_INTERVAL:g}")
    if (isinstance(config.max_consecutive_failures, bool) or not isinstance(config.max_consecutive_failures, int)
            or not 1 <= config.max_consecutive_failures <= 100):
        raise ConfigurationError("max_consecutive_failures must be an integer from 1 to 100")
    try:
        validate_limits(config.outbox_max_hours, config.outbox_max_bytes)
    except ValueError as exc:
        raise ConfigurationError(str(exc)) from None
    if config.core_key_ref and (not isinstance(config.core_key_ref, str) or not SECRET_REF.fullmatch(config.core_key_ref)):
        raise ConfigurationError("core_key_ref is not a valid secret reference")
    if config.source_code and (not isinstance(config.source_code, str) or not SOURCE_CODE.fullmatch(config.source_code)):
        raise ConfigurationError("source_code is not a valid Core source code")
    if not isinstance(config.simulator, bool):
        raise ConfigurationError("simulator must be true or false")
    if not isinstance(config.settings, Mapping) or not isinstance(config.secret_refs, Mapping):
        raise ConfigurationError("settings and secret_refs must be objects")
    fields = {f.name: f for f in registration.descriptor.required_config}
    plain_required = {n for n, f in fields.items() if not f.secret}
    secret_fields = {n for n, f in fields.items() if f.secret}
    allowed = plain_required | set(registration.optional_settings)
    for name, value in config.settings.items():
        if not isinstance(name, str) or not SETTING_NAME.fullmatch(name):
            raise ConfigurationError("setting names must be snake_case")
        if name in secret_fields or SENSITIVE_NAME.search(name):
            raise ConfigurationError(f"setting {name!r} is a credential: supply it as a secret reference, not a setting")
        if name not in allowed:
            raise ConfigurationError(f"setting {name!r} is not defined by this adapter")
        if not isinstance(value, (str, int, float, bool)):
            raise ConfigurationError(f"setting {name!r} must be a string, number or boolean")
        if isinstance(value, str) and (len(value) > MAX_SETTING_TEXT or any(ord(c) < 32 for c in value)):
            raise ConfigurationError(f"setting {name!r} is too long or contains control characters")
    missing = sorted(plain_required - set(config.settings))
    if missing:
        raise ConfigurationError(f"missing required setting(s): {', '.join(missing)}")
    for name, ref in config.secret_refs.items():
        if name not in secret_fields:
            raise ConfigurationError(f"{name!r} is not a secret field of this adapter")
        if not isinstance(ref, str) or not SECRET_REF.fullmatch(ref):
            raise ConfigurationError(f"secret reference for {name!r} is not a valid reference")
    missing = sorted(secret_fields - set(config.secret_refs))
    if missing:
        raise ConfigurationError(f"missing secret reference(s): {', '.join(missing)}")
    if registration.validate_settings is not None:
        try:
            registration.validate_settings(config.settings)
        except ValueError as exc:
            raise ConfigurationError(str(exc)) from None


def resolve_secrets(config: InstanceConfig, store: SecretStore) -> dict[str, str]:
    """Resolve every secret reference. Called only at initialisation; the result is never stored on the config."""
    out = {}
    for name, ref in config.secret_refs.items():
        value = store.resolve(ref)
        if not isinstance(value, str) or not value:
            raise ConfigurationError(f"secret for {name!r} resolved to an empty value")
        out[name] = value
    return out
