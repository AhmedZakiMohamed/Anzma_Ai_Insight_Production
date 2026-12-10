"""The real Config box: loads Settings and reports its own health (docs/BLACK_BOX_ARCHITECTURE.md sections 2.1, 7)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from app.boxes.config.errors import ConfigError
from app.boxes.config.impl.settings import Settings, auth_off_warning, load_settings, validate_security


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    latency_ms: float | None
    message: str


@dataclass(frozen=True)
class BoxHealth:
    box: str
    status: str                       # "ok" | "degraded" | "down"
    contract_version: str
    checks: tuple[Check, ...]


class ConfigBox:
    def __init__(self, environ: Mapping[str, str] | None = None, contract_version: str = ""):
        self._environ = environ
        self._version = contract_version

    def load_settings(self, environ: Mapping[str, str] | None = None) -> Settings:
        return load_settings(self._environ if environ is None else environ)

    def health(self) -> BoxHealth:
        """Never raises. Messages carry no values, only names and the reason."""
        try:
            settings = self.load_settings()
        except Exception as exc:
            reason = exc.message if isinstance(exc, ConfigError) else type(exc).__name__
            return BoxHealth("config", "down", self._version, (Check("settings", False, None, reason),))
        checks = [Check("settings", True, None, "settings loaded")]
        try:
            validate_security(settings.auth)
            checks.append(Check("security", True, None, "security configuration accepted"))
        except ConfigError as exc:
            return BoxHealth("config", "down", self._version, (*checks, Check("security", False, None, exc.message)))
        warning = auth_off_warning(settings.auth)
        checks.append(Check("auth_enabled", warning is None, None, warning or "authentication is on"))
        return BoxHealth("config", "ok" if warning is None else "degraded", self._version, tuple(checks))
