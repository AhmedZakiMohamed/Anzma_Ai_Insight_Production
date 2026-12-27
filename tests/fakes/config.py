"""Fake Config box for tests of other boxes and for the contract test: fixed Settings, no environment."""
from __future__ import annotations

from app.boxes.config.api import Settings, load_settings

CONTRACT_VERSION = "2.6.0"


class FakeConfig:
    def __init__(self, settings: Settings | None = None):
        self._settings = settings or load_settings({})

    def load_settings(self, environ=None) -> Settings:
        return self._settings

    def db(self, environ=None):
        return self._settings.db

    def model(self, environ=None):
        return self._settings.model

    def chat(self, environ=None):
        return self._settings.chat

    def auth(self, environ=None):
        return self._settings.auth

    def connectors(self, environ=None):
        return self._settings.connectors

    def discovery(self, environ=None):
        return self._settings.discovery

    def login_rate_limit(self, environ=None):
        return self._settings.rate_limit.login

    def account_link_rate_limit(self, environ=None, log=None):
        return self._settings.rate_limit.account_link

    def cors_origins(self, environ=None, log=None):
        return self._settings.cors

    def coverage_attestations_file(self, environ=None):
        return self._settings.analytics.coverage_attestations_file

    def health(self) -> dict:
        return {"box": "config", "status": "ok", "contract_version": CONTRACT_VERSION,
                "checks": [{"name": "settings", "ok": True, "latency_ms": None, "message": "fake"}]}
