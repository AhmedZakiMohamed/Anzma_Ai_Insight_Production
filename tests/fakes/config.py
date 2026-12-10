"""Fake Config box for tests of other boxes and for the contract test: fixed Settings, no environment."""
from __future__ import annotations

from app.boxes.config.api import BoxHealth, Check, Settings, load_settings

CONTRACT_VERSION = "1.0.0"


class FakeConfig:
    def __init__(self, settings: Settings | None = None):
        self._settings = settings or load_settings({})

    def load_settings(self, environ=None) -> Settings:
        return self._settings

    def health(self) -> BoxHealth:
        return BoxHealth("config", "ok", CONTRACT_VERSION, (Check("settings", True, None, "fake"),))
