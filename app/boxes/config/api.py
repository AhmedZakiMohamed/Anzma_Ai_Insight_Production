"""Public contract of the Config box (docs/BLACK_BOX_ARCHITECTURE.md section 2.1). The only module other code may import.

Other modules read one section at a time through the box (``config_box().db()`` ...) at call time: it reads the process
environment exactly as the ``os.getenv`` calls it replaced, so behaviour and test patching are unchanged.
"""
from __future__ import annotations

import logging
from typing import Mapping, Protocol

from app.boxes.config.errors import (ConfigError, InsecureConfiguration, InvalidSetting,  # noqa: F401  (re-exported)
                                     MailConfigurationError, MissingSecret)
from app.boxes.config.impl.box import ConfigBox
from app.boxes.config.impl.dotenv_filter import load_dotenv_file, load_process_dotenv  # noqa: F401
from app.boxes.config.impl.freshness_defaults import (BUILDING_TIMEZONE, NON_WORKING_WEEKDAYS,  # noqa: F401
                                                      WORK_END_LOCAL, WORK_START_LOCAL, building_time)
from app.boxes.config.impl.reference_data import (ALERT_THRESHOLDS, FAULT_EVENTS, FAULT_RECOVERY_PAIRS,  # noqa: F401
                                                  NOT_COUNTED_EVENTS, SYSTEM_CODES)
from app.boxes.config.impl.settings import (COVERAGE_FILE_ENV, AnalyticsSettings, AuthSettings,  # noqa: F401
                                            ChatSettings, ConnectorSettings, DbSettings, DiscoverySettings,
                                            FreshnessSettings, LoginSettings, LoopSettings, MailSettings, ModelSettings,
                                            RateLimits, RateLimitSettings, Settings, SourceLivenessConfig,
                                            auth_off_warning, load_settings,
                                            snapshot_max_age_seconds,
                                            validate_security)

CONTRACT_VERSION = "2.8.0"   # 2.8.0: building_time, the working-hours check (tickets; MINOR, additive). 2.7.0: DiscoverySettings.ca_file (private CA for the runtime's TLS endpoint; MINOR, additive). 2.6.0: ChatSettings.mode (CHAT_MODE router|conversation) + the chat() section reader (MINOR). 2.5.0: DiscoverySettings.create_assets (ANZMA_DISCOVERY_CREATE_ASSETS, MINOR). 2.4.0: DiscoverySettings.accept_test_data (ANZMA_DISCOVERY_ACCEPT_TEST_DATA, MINOR)
#                              2.3.0: Settings.discovery + discovery() reader (ANZMA_DISCOVERY_*, MINOR)
#                              2.0.0: health() returns plain data instead of BoxHealth (MAJOR, no consumer yet); section readers added
#                              2.2.0: ALERT_THRESHOLDS + fault-event reference constants re-exported (G-68/G-69, MINOR)
#                              2.1.0: ModelSettings.provider (MODEL_PROVIDER, default "ollama") for the Model box (MINOR)


class ConfigAPI(Protocol):
    def load_settings(self, environ: Mapping[str, str] | None = None) -> Settings: ...

    # Section readers (call time; ``environ`` None = the process environment).
    def db(self, environ: Mapping[str, str] | None = None) -> DbSettings: ...

    def model(self, environ: Mapping[str, str] | None = None) -> ModelSettings: ...

    def chat(self, environ: Mapping[str, str] | None = None) -> ChatSettings: ...

    def auth(self, environ: Mapping[str, str] | None = None) -> AuthSettings: ...

    def connectors(self, environ: Mapping[str, str] | None = None) -> ConnectorSettings: ...

    def discovery(self, environ: Mapping[str, str] | None = None) -> DiscoverySettings: ...

    def login_rate_limit(self, environ: Mapping[str, str] | None = None) -> RateLimitSettings: ...

    def account_link_rate_limit(self, environ: Mapping[str, str] | None = None,
                                log: logging.Logger | None = None) -> RateLimitSettings: ...

    def cors_origins(self, environ: Mapping[str, str] | None = None,
                     log: logging.Logger | None = None) -> tuple[str, ...]: ...

    def coverage_attestations_file(self, environ: Mapping[str, str] | None = None) -> str: ...

    def health(self) -> dict:
        """Plain data, never raises: {"box", "status": ok|degraded|down, "contract_version",
        "checks": [{"name", "ok", "latency_ms", "message"}]}. The shell turns it into its BoxHealth."""


def config_box(environ: Mapping[str, str] | None = None) -> ConfigAPI:
    """The real implementation (``environ`` None = the process environment)."""
    return ConfigBox(environ, CONTRACT_VERSION)
