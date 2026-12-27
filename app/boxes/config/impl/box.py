"""The real Config box: loads Settings and reports its own health (docs/BLACK_BOX_ARCHITECTURE.md sections 2.1, 7)."""
from __future__ import annotations

import logging
from typing import Mapping

from app.boxes.config.errors import ConfigError
from app.boxes.config.impl import settings as s
from app.boxes.config.impl.settings import Settings, auth_off_warning, validate_security


def _health(status: str, version: str, checks: list[dict]) -> dict:
    """Plain-data health (the shell turns it into its own BoxHealth); a box never imports the shell."""
    return {"box": "config", "status": status, "contract_version": version, "checks": checks}


def _check(name: str, ok: bool, message: str) -> dict:
    return {"name": name, "ok": ok, "latency_ms": None, "message": message}


class ConfigBox:
    """``environ`` None = the process environment, read at call time (tests and runners change it between calls)."""

    def __init__(self, environ: Mapping[str, str] | None = None, contract_version: str = ""):
        self._environ = environ
        self._version = contract_version

    def _env(self, environ):
        return self._environ if environ is None else environ

    def load_settings(self, environ: Mapping[str, str] | None = None) -> Settings:
        return s.load_settings(self._env(environ))

    # One section at a time, for callers that read the environment at call time (same readers as in load_settings).
    def db(self, environ=None) -> s.DbSettings:
        return s.load_db_settings(self._env(environ))

    def model(self, environ=None) -> s.ModelSettings:
        return s.load_model_settings(self._env(environ))

    def chat(self, environ=None) -> s.ChatSettings:
        return s.load_chat_settings(self._env(environ))

    def auth(self, environ=None) -> s.AuthSettings:
        return s.load_auth_settings(self._env(environ))

    def connectors(self, environ=None) -> s.ConnectorSettings:
        return s.load_connector_settings(self._env(environ))

    def discovery(self, environ=None) -> s.DiscoverySettings:
        return s.load_discovery_settings(self._env(environ))

    def login_rate_limit(self, environ=None) -> s.RateLimitSettings:
        return s.load_login_rate_limit(self._env(environ))

    def account_link_rate_limit(self, environ=None, log: logging.Logger | None = None) -> s.RateLimitSettings:
        return s.load_account_link_rate_limit(self._env(environ), log=log)

    def cors_origins(self, environ=None, log: logging.Logger | None = None) -> tuple[str, ...]:
        return s.load_cors_origins(self._env(environ), log)

    def coverage_attestations_file(self, environ=None) -> str:
        return s.load_coverage_attestations_file(self._env(environ))

    def health(self) -> dict:
        """Never raises. Messages carry no values, only names and the reason."""
        try:
            settings = self.load_settings()
        except Exception as exc:
            reason = exc.message if isinstance(exc, ConfigError) else type(exc).__name__
            return _health("down", self._version, [_check("settings", False, reason)])
        checks = [_check("settings", True, "settings loaded")]
        try:
            validate_security(settings.auth)
            checks.append(_check("security", True, "security configuration accepted"))
        except ConfigError as exc:
            return _health("down", self._version, [*checks, _check("security", False, exc.message)])
        warning = auth_off_warning(settings.auth)
        checks.append(_check("auth_enabled", warning is None, warning or "authentication is on"))
        return _health("ok" if warning is None else "degraded", self._version, checks)
