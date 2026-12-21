"""Connector configuration, read from environment variables. The password never appears in repr, logs or errors."""
from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from typing import Mapping
from urllib.parse import urlsplit

EWS_PATH = "/EcoStruxure/DataExchange"
LOOPBACK = {"localhost", "127.0.0.1", "::1"}


class ConfigError(ValueError):
    """Invalid connector configuration. The message names the variable, never a value."""


def _int(env: Mapping[str, str], name: str, default: int, low: int, high: int) -> int:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ConfigError(f"{name} must be an integer") from None
    if not low <= value <= high:
        raise ConfigError(f"{name} must be between {low} and {high}")
    return value


def _float(env: Mapping[str, str], name: str, default: float, low: float, high: float) -> float:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        raise ConfigError(f"{name} must be a number") from None
    if not low <= value <= high:
        raise ConfigError(f"{name} must be between {low} and {high}")
    return value


def _bool(env: Mapping[str, str], name: str, default: bool) -> bool:
    raw = env.get(name, "").strip().lower()
    if not raw:
        return default
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    raise ConfigError(f"{name} must be true or false")


@dataclass(frozen=True)
class EboConfig:
    base_url: str
    user: str
    password: str = field(repr=False)
    verify_tls: bool = True
    root_id: str | None = None
    container_batch: int = 5
    max_nodes: int = 5000
    max_depth: int = 20
    request_delay: float = 0.0
    timeout: float = 30.0  # per request; EBO outliers reach 20 s
    ca_file: str | None = None  # PEM file of the CA that signed the EBO server certificate; verification stays ON and trusts ONLY this file

    def __post_init__(self) -> None:
        parts = urlsplit(self.base_url) if isinstance(self.base_url, str) else None
        try:
            port = parts.port if parts else None
        except ValueError:
            port = -1
        if (parts is None or parts.scheme not in {"http", "https"} or not parts.hostname or port == -1
                or parts.username is not None or parts.password is not None or parts.query or parts.fragment
                or parts.path not in {"", "/"}):
            raise ConfigError("EBO_BASE_URL must be scheme://host[:port] without path, credentials, query or fragment")
        if parts.scheme != "https" and parts.hostname.lower() not in LOOPBACK:
            raise ConfigError("EBO_BASE_URL must use HTTPS outside loopback development")
        if not self.user or not self.password:
            raise ConfigError("EBO_USER and EBO_PASSWORD are required")
        if self.ca_file is not None:
            if not isinstance(self.ca_file, str) or not self.ca_file.strip() or "\x00" in self.ca_file:
                raise ConfigError("EBO_CA_FILE must be a non-empty path")
            if not self.verify_tls:
                raise ConfigError("EBO_CA_FILE cannot be combined with EBO_VERIFY_TLS=false")
        if self.root_id is not None and not self.root_id.startswith("00/"):
            raise ConfigError("EBO_ROOT_ID must be a container id starting with 00/")
        if not 1 <= self.container_batch <= 50:
            raise ConfigError("EBO_CONTAINER_BATCH must be between 1 and 50")
        if self.max_nodes < 1 or self.max_depth < 0 or self.request_delay < 0 or self.timeout <= 0:
            raise ConfigError("caps, delay and timeout must be positive")

    @property
    def endpoint(self) -> str:
        """The SOAP endpoint. Always built from configuration: the soap:address inside the WSDL is a placeholder."""
        return self.base_url.rstrip("/") + EWS_PATH

    @property
    def wsdl_url(self) -> str:
        return self.endpoint + "?wsdl"

    def with_caps(self, *, max_nodes: int | None = None, max_depth: int | None = None) -> "EboConfig":
        return replace(self, max_nodes=self.max_nodes if max_nodes is None else max_nodes,
                       max_depth=self.max_depth if max_depth is None else max_depth)

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None, *, require_password: bool = True) -> "EboConfig":
        env = os.environ if environ is None else environ
        missing = [n for n in ("EBO_BASE_URL", "EBO_USER") + (("EBO_PASSWORD",) if require_password else ())
                   if not env.get(n, "").strip()]
        if missing:
            raise ConfigError("missing environment variable(s): " + ", ".join(missing))
        return cls(
            base_url=env["EBO_BASE_URL"].strip(), user=env["EBO_USER"], password=env.get("EBO_PASSWORD", "") or "-",
            verify_tls=_bool(env, "EBO_VERIFY_TLS", True),
            ca_file=env.get("EBO_CA_FILE", "").strip() or None,
            root_id=env.get("EBO_ROOT_ID", "").strip() or None,
            container_batch=_int(env, "EBO_CONTAINER_BATCH", 5, 1, 50),
            max_nodes=_int(env, "EBO_MAX_NODES", 5000, 1, 1_000_000),
            max_depth=_int(env, "EBO_MAX_DEPTH", 20, 0, 200),
            request_delay=_float(env, "EBO_REQUEST_DELAY", 0.0, 0.0, 60.0),
        )
