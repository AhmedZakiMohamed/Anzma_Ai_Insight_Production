"""Typed errors of the Config box (docs/BLACK_BOX_ARCHITECTURE.md section 7). Messages never contain secret values."""


class ConfigError(Exception):
    code = "CONFIG_ERROR"
    retryable = False

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class InvalidSetting(ConfigError, ValueError):
    """A setting has a value the app cannot use (ValueError too, as the readers it replaced raised)."""
    code = "CONFIG_INVALID_SETTING"


class MailConfigurationError(InvalidSetting):
    """Mail settings are absent or invalid; never includes secret values."""
    code = "CONFIG_MAIL_INVALID"


class InsecureConfiguration(ConfigError, RuntimeError):
    """The combination of settings is not allowed for this environment (the app must not start)."""
    code = "CONFIG_INSECURE"


class MissingSecret(ConfigError, RuntimeError):
    """A required secret is not set (the message names the setting, never a value). The caller must not connect."""
    code = "CONFIG_MISSING_SECRET"
