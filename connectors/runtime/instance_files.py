"""Instance configuration files (owner decision D1): one versioned JSON file per connector instance, read once at startup.

``<instance_id>.json`` holds ``format``, ``instance_id``, ``adapter_id`` and optionally ``settings``, ``secret_refs``,
``interval_seconds``, ``max_consecutive_failures``, ``outbox_max_hours``, ``outbox_max_bytes``, ``source_code`` and ``simulator`` (discovery). Credentials appear only as secret REFERENCES. One invalid file never stops the
others from loading: it is reported (file name and a message that names fields, never values) and skipped.
"""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass

from .config import ConfigurationError, InstanceConfig, validate_instance_config
from .registry import ConnectorRegistry, RegistryError

FORMAT = "anzma-instance/1"
MAX_FILE_BYTES = 65536
MAX_FILES = 1000
_KEYS = {"format", "instance_id", "adapter_id", "settings", "secret_refs", "interval_seconds", "max_consecutive_failures",
         "core_key_ref", "outbox_max_hours", "outbox_max_bytes", "source_code", "simulator"}


@dataclass(frozen=True)
class LoadedInstance:
    config: InstanceConfig
    digest: str          # identity of the configuration the saved runtime state belongs to
    file: str


@dataclass(frozen=True)
class LoadError:
    file: str
    error: str


def config_digest(config: InstanceConfig) -> str:
    """sha256 over the canonical content of a VALIDATED config (key order and 300 vs 300.0 do not matter). Holds no secret: only references."""
    canonical = {"instance_id": config.instance_id, "adapter_id": config.adapter_id, "settings": dict(config.settings),
                 "secret_refs": dict(config.secret_refs), "interval_seconds": float(config.interval_seconds),
                 "max_consecutive_failures": int(config.max_consecutive_failures)}
    if config.core_key_ref:       # added only when set, so the digest (and the saved state) of an existing file does not change
        canonical["core_key_ref"] = config.core_key_ref
    if config.source_code:
        canonical["source_code"] = config.source_code
    if config.simulator:
        canonical["simulator"] = True
    if config.outbox_max_hours != 72.0:
        canonical["outbox_max_hours"] = float(config.outbox_max_hours)
    if config.outbox_max_bytes != 1 << 30:
        canonical["outbox_max_bytes"] = int(config.outbox_max_bytes)
    return hashlib.sha256(json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")).hexdigest()


def _reject_constant(name: str):
    raise ValueError(name)


def parse_instance_file(raw: bytes, expected_id: str, registry: ConnectorRegistry) -> InstanceConfig:
    try:
        document = json.loads(raw.decode("utf-8"), parse_constant=_reject_constant)
    except UnicodeDecodeError:
        raise ConfigurationError("the file is not valid UTF-8") from None
    except json.JSONDecodeError as exc:
        raise ConfigurationError(f"the file is not valid JSON (line {exc.lineno})") from None
    except ValueError:
        raise ConfigurationError("the file is not valid JSON (NaN and Infinity are not allowed)") from None
    if not isinstance(document, dict):
        raise ConfigurationError("the file must contain one JSON object")
    if document.get("format") != FORMAT:
        raise ConfigurationError(f"format must be {FORMAT!r}")
    unknown = sorted(str(k) for k in set(document) - _KEYS)
    if unknown:
        raise ConfigurationError(f"unknown field(s): {', '.join(unknown)[:200]}")
    instance_id, adapter_id = document.get("instance_id"), document.get("adapter_id")
    if not isinstance(instance_id, str) or not isinstance(adapter_id, str):
        raise ConfigurationError("instance_id and adapter_id are required text fields")
    if instance_id != expected_id:
        raise ConfigurationError("the file name must be <instance_id>.json")
    try:
        registration = registry.get(adapter_id)
    except RegistryError:
        raise ConfigurationError("the adapter is not registered in this runtime") from None
    fields = {k: document[k] for k in ("settings", "secret_refs", "interval_seconds", "max_consecutive_failures", "core_key_ref",
                                                                                          "outbox_max_hours", "outbox_max_bytes", "source_code", "simulator") if k in document}
    config = InstanceConfig(instance_id, adapter_id, **fields)
    validate_instance_config(config, registration)
    return config


def load_directory(directory: str, registry: ConnectorRegistry) -> tuple[list[LoadedInstance], list[LoadError]]:
    """Every ``*.json`` file in ``directory`` (hidden names ignored): ``(valid instances, per-file errors)``. A missing directory is fatal."""
    if not os.path.isdir(directory):
        raise ConfigurationError("the instance configuration directory does not exist")
    loaded: list[LoadedInstance] = []
    errors: list[LoadError] = []
    names = sorted(n for n in os.listdir(directory) if n.endswith(".json") and not n.startswith("."))
    if len(names) > MAX_FILES:
        errors.append(LoadError("*", f"more than {MAX_FILES} instance files; only the first {MAX_FILES} are read"))
        names = names[:MAX_FILES]
    for name in names:
        path = os.path.join(directory, name)
        try:
            info = os.stat(path)
            if not os.path.isfile(path):
                raise ConfigurationError("not a regular file")
            if info.st_size > MAX_FILE_BYTES:
                raise ConfigurationError(f"the file is larger than {MAX_FILE_BYTES} bytes")
            with open(path, "rb") as handle:
                raw = handle.read(MAX_FILE_BYTES + 1)
            config = parse_instance_file(raw, name[: -len(".json")], registry)
            loaded.append(LoadedInstance(config, config_digest(config), name))
        except ConfigurationError as exc:
            errors.append(LoadError(name, str(exc)[:300]))
        except OSError:
            errors.append(LoadError(name, "the file could not be read"))
    return loaded, errors
