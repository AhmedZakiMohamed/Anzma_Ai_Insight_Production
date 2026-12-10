"""Public contract of the Config box (docs/BLACK_BOX_ARCHITECTURE.md section 2.1). The only module other code may import.

Until the Container exists (step 9) other modules call the section loaders (``load_db_settings`` ...) at call time: they
read the process environment exactly as the ``os.getenv`` calls they replaced, so behaviour and test patching are unchanged.
"""
from __future__ import annotations

from typing import Mapping, Protocol

from app.boxes.config.errors import (ConfigError, InsecureConfiguration, InvalidSetting,  # noqa: F401  (re-exported)
                                     MailConfigurationError)
from app.boxes.config.impl.box import BoxHealth, Check, ConfigBox  # noqa: F401
from app.boxes.config.impl.dotenv_filter import load_dotenv_file, load_process_dotenv  # noqa: F401
from app.boxes.config.impl.freshness_defaults import (BUILDING_TIMEZONE, NON_WORKING_WEEKDAYS,  # noqa: F401
                                                      WORK_END_LOCAL, WORK_START_LOCAL)
from app.boxes.config.impl.reference_data import SYSTEM_CODES  # noqa: F401
from app.boxes.config.impl.settings import (COVERAGE_FILE_ENV, AnalyticsSettings, AuthSettings,  # noqa: F401
                                            ChatSettings, ConnectorSettings, DbSettings, FreshnessSettings,
                                            LoginSettings, LoopSettings, MailSettings, ModelSettings,
                                            RateLimits, RateLimitSettings, Settings, SourceLivenessConfig,
                                            auth_off_warning, load_account_link_rate_limit, load_auth_settings,
                                            load_connector_settings, load_cors_origins,
                                            load_coverage_attestations_file, load_db_settings, load_login_rate_limit,
                                            load_model_settings, load_settings, snapshot_max_age_seconds,
                                            validate_security)

CONTRACT_VERSION = "1.0.0"


class ConfigAPI(Protocol):
    def load_settings(self, environ: Mapping[str, str] | None = None) -> Settings: ...

    def health(self) -> BoxHealth: ...


def config_box(environ: Mapping[str, str] | None = None) -> ConfigAPI:
    """The real implementation (``environ`` None = the process environment)."""
    return ConfigBox(environ, CONTRACT_VERSION)
