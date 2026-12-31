"""One typed, frozen ``Settings`` object: the only module of the application that reads the process environment.

Every loader takes a mapping (``environ``); ``None`` means ``os.environ`` read at call time, exactly like the
``os.getenv`` calls it replaced, so tests pass a dict and never touch the process environment. Defaults and invalid-value
handling are the ones of the old readers (listed in tests/unit/test_config_settings.py). Secrets are excluded from ``repr``.
"""
from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field
from email.utils import parseaddr
from typing import Callable, Mapping
from urllib.parse import urlsplit

from app.boxes.config.errors import InsecureConfiguration, InvalidSetting, MailConfigurationError

logger = logging.getLogger("anzma.config")
_FRESHNESS_LOG = logging.getLogger("anzma.freshness")
_FALSE = frozenset({"0", "false", "no", "off"})
_TRUE = frozenset({"1", "true", "yes", "on"})
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_WARNED: set[str] = set()
_WARNED_INVALID = False


def _env(environ: Mapping[str, str] | None) -> Mapping[str, str]:
    return os.environ if environ is None else environ


def _flag(values: Mapping[str, str], name: str) -> bool:
    return values.get(name, "false").strip().lower() in _TRUE


def _positive_int(values: Mapping[str, str], name: str, default: int,
                  warn: Callable[[str, int], None] | None = None) -> int:
    """A positive integer, else ``default`` (``warn`` is called when the variable is set but unusable)."""
    raw = values.get(name)
    if raw is None:
        return default
    try:
        value = int(raw)
        if value > 0:
            return value
    except (TypeError, ValueError):
        pass
    if warn:
        warn(name, default)
    return default


def _ranged_int(raw, default: int, low: int, high: int) -> int:
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return value if low <= value <= high else default


def _strict_int(values: Mapping[str, str], name: str, default: str) -> int:
    try:
        return int(values.get(name, default))
    except (TypeError, ValueError):
        raise InvalidSetting(f"{name} must be an integer.") from None


def _warn_once(name: str, default: int) -> None:
    if name not in _WARNED:
        _FRESHNESS_LOG.warning("Invalid %s; using safe default %d", name, default)
        _WARNED.add(name)


# ---------------------------------------------------------------- db
@dataclass(frozen=True)
class DbSettings:
    host: str = "localhost"
    port: str = "5432"
    dbname: str = "anzma"
    user: str = "postgres"
    password: str | None = field(default=None, repr=False)   # None = PGPASSWORD not set (callers keep their own fallback)
    driver: str = ""                                          # ANZMA_DRIVER: "psycopg2" | "psycopg" forces one driver
    environment: str = "development"                          # ANZMA_ENVIRONMENT: only "local" may run without PGPASSWORD (G-42)

    def connect_kwargs(self) -> dict:
        return {"host": self.host, "port": self.port, "dbname": self.dbname, "user": self.user,
                "password": self.password or ""}


def load_db_settings(environ: Mapping[str, str] | None = None) -> DbSettings:
    v = _env(environ)
    return DbSettings(host=v.get("PGHOST", "localhost"), port=v.get("PGPORT", "5432"),
                      dbname=v.get("PGDATABASE", "anzma"), user=v.get("PGUSER", "postgres"),
                      password=v.get("PGPASSWORD"), driver=v.get("ANZMA_DRIVER", "").lower(),
                      environment=v.get("ANZMA_ENVIRONMENT", "development").strip().lower())


# ---------------------------------------------------------------- model
def _redact_userinfo(url: str) -> str:
    """``http://user:pass@host`` -> ``http://***@host`` (also without a scheme)."""
    return re.sub(r"^((?:[a-z][a-z0-9+.-]*://)?)[^/@]*@", r"\1***@", url, flags=re.I)


@dataclass(frozen=True, repr=False)
class ModelSettings:
    host: str = "http://localhost:11434"        # OLLAMA_HOST may carry user:pass@ -> redacted in repr (G-38)
    model: str = "qwen2.5:3b"
    timeout: int = 120
    provider: str = "ollama"                    # MODEL_PROVIDER: the Model box factory switch (step 10)

    def __repr__(self) -> str:
        return f"ModelSettings(host={_redact_userinfo(self.host)!r}, model={self.model!r}, timeout={self.timeout!r})"


def load_model_settings(environ: Mapping[str, str] | None = None) -> ModelSettings:
    v = _env(environ)
    return ModelSettings(host=v.get("OLLAMA_HOST", "http://localhost:11434"), model=v.get("OLLAMA_MODEL", "qwen2.5:3b"),
                         timeout=_strict_int(v, "OLLAMA_TIMEOUT", "120"), provider=v.get("MODEL_PROVIDER", "ollama"))


# ---------------------------------------------------------------- auth
@dataclass(frozen=True)
class AuthSettings:
    disabled: bool = False
    environment: str = "development"
    cookie_secure: bool = False
    legacy_token_enabled: bool = True
    api_token: str = field(default="", repr=False)
    password_reset_token_minutes: int = 30
    invitation_token_hours: int = 72


def load_auth_settings(environ: Mapping[str, str] | None = None) -> AuthSettings:
    v = _env(environ)
    return AuthSettings(
        disabled=_flag(v, "ANZMA_AUTH_DISABLED"),
        environment=v.get("ANZMA_ENVIRONMENT", "development").strip().lower(),
        cookie_secure=_flag(v, "ANZMA_COOKIE_SECURE"),
        legacy_token_enabled=v.get("ANZMA_LEGACY_TOKEN_ENABLED", "true").strip().lower() not in _FALSE,
        api_token=v.get("ANZMA_API_TOKEN", ""),
        password_reset_token_minutes=_ranged_int(v.get("ANZMA_PASSWORD_RESET_TOKEN_MINUTES", "30"), 30, 1, 1440),
        invitation_token_hours=_ranged_int(
            v.get("ANZMA_INVITATION_TOKEN_HOURS", v.get("ANZMA_ACCOUNT_TOKEN_HOURS", "72")), 72, 1, 720))


def auth_off_warning(auth: AuthSettings) -> str | None:
    """The text logged whenever authentication is off (None when it is on)."""
    if not auth.disabled:
        return None
    return (f"SECURITY WARNING: authentication and role checks are OFF (ANZMA_AUTH_DISABLED=true, "
            f"ANZMA_ENVIRONMENT={auth.environment}). Every request is accepted without sign-in and nothing is audited. "
            "Use this only on a local demo machine.")


def validate_security(auth: AuthSettings) -> None:
    """Fail closed for explicitly production deployments; retain local HTTP demo defaults.

    Turning authentication off is allowed only when the operator explicitly marks the
    install as a local demo (ANZMA_ENVIRONMENT=local). The "development" default is not
    enough, so a real site cannot boot with no RBAC or audit by accident (review finding H6).
    """
    if auth.disabled and auth.environment != "local":
        raise InsecureConfiguration("ANZMA_AUTH_DISABLED=true is allowed only with ANZMA_ENVIRONMENT=local "
                                    "(a local demo); set ANZMA_AUTH_DISABLED=false for any other install.")
    if auth.environment != "production":
        return
    if not auth.cookie_secure:
        raise InsecureConfiguration("ANZMA_COOKIE_SECURE must be true in production behind HTTPS.")
    if auth.legacy_token_enabled and len(auth.api_token) < 32:
        raise InsecureConfiguration("ANZMA_API_TOKEN must contain at least 32 characters when service auth is enabled.")


@dataclass(frozen=True)
class LoginSettings:
    max_failures: int = 5
    lock_minutes: int = 15
    session_hours: int = 8
    touch_seconds: int = 60

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "LoginSettings":
        v = _env(environ)
        return cls(max_failures=_positive_int(v, "ANZMA_LOGIN_MAX_FAILURES", 5),
                   lock_minutes=_positive_int(v, "ANZMA_LOGIN_LOCK_MINUTES", 15),
                   session_hours=_positive_int(v, "ANZMA_SESSION_HOURS", 8))


# ---------------------------------------------------------------- rate limits
@dataclass(frozen=True)
class RateLimitSettings:
    per_minute: int = 60
    burst: int = 10

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None,
                 log: logging.Logger | None = None) -> "RateLimitSettings":
        """The per-source ingestion limit."""
        return _rate_limit(_env(environ), "ANZMA_INGEST_RATE_LIMIT_PER_MIN", "ANZMA_INGEST_RATE_LIMIT_BURST", 60, 10,
                           logging.getLogger("anzma.ingestion.rate_limit") if log is None else log)


def _rate_limit(values, per_min_name, burst_name, per_min, burst, sink) -> RateLimitSettings:
    warn = (lambda name, default: sink.warning("Invalid %s; using safe default %d.", name, default)) if sink else None
    return RateLimitSettings(_positive_int(values, per_min_name, per_min, warn),
                             _positive_int(values, burst_name, burst, warn))


def load_login_rate_limit(environ: Mapping[str, str] | None = None) -> RateLimitSettings:
    return _rate_limit(_env(environ), "ANZMA_LOGIN_RATE_LIMIT_PER_MIN", "ANZMA_LOGIN_RATE_LIMIT_BURST", 30, 10, None)


def load_account_link_rate_limit(environ: Mapping[str, str] | None = None,
                                 log: logging.Logger | None = None) -> RateLimitSettings:
    return _rate_limit(_env(environ), "ANZMA_ACCOUNT_LINK_RATE_LIMIT_PER_MIN", "ANZMA_ACCOUNT_LINK_RATE_LIMIT_BURST",
                       10, 5, logger if log is None else log)


@dataclass(frozen=True)
class RateLimits:
    ingest: RateLimitSettings
    login: RateLimitSettings
    account_link: RateLimitSettings


# ---------------------------------------------------------------- mail (validated on demand: the app starts without SMTP)
@dataclass(frozen=True)
class MailSettings:
    provider: str
    host: str
    port: int
    username: str | None
    password: str | None = field(repr=False)
    security: str
    from_email: str
    from_name: str
    timeout_seconds: float
    frontend_url: str
    invitation_accept_path: str
    password_reset_path: str
    environment: str
    support_email: str = ""   # where "Ask Anzma" messages go; empty = the feature says it is not set up

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "MailSettings":
        values = _env(environ)
        provider = str(values.get("MAIL_PROVIDER", "smtp")).strip().lower()
        if provider != "smtp":
            raise MailConfigurationError("MAIL_PROVIDER must be smtp; no other transport is configured yet.")

        host = str(values.get("MAIL_HOST", "")).strip()
        raw_port = str(values.get("MAIL_PORT", "")).strip()
        from_email = str(values.get("MAIL_FROM_EMAIL", "")).strip()
        username = str(values.get("MAIL_USERNAME", "")).strip() or None
        password = str(values.get("MAIL_PASSWORD", "")) or None
        security = str(values.get("MAIL_SECURITY", "starttls")).strip().lower()
        from_name = str(values.get("MAIL_FROM_NAME", "Anzma")).strip()
        raw_timeout = str(values.get("MAIL_TIMEOUT_SECONDS", "15")).strip()
        frontend_url = str(values.get("FRONTEND_URL", "")).strip().rstrip("/")
        invite_path = str(values.get("INVITATION_ACCEPT_PATH", "/accept-invitation")).strip()
        reset_path = str(values.get("PASSWORD_RESET_PATH", "/reset-password")).strip()
        environment = str(values.get("ANZMA_ENVIRONMENT", "development")).strip().lower()

        if not host or any(ch in host for ch in "\r\n\x00"):
            raise MailConfigurationError("MAIL_HOST is required and must be a valid host name.")
        try:
            port = int(raw_port)
        except ValueError as exc:
            raise MailConfigurationError("MAIL_PORT must be an integer from 1 through 65535.") from exc
        if not 1 <= port <= 65535:
            raise MailConfigurationError("MAIL_PORT must be an integer from 1 through 65535.")
        if security not in {"starttls", "ssl", "tls"}:
            raise MailConfigurationError("MAIL_SECURITY must be starttls or ssl/tls.")
        if bool(username) != bool(password):
            raise MailConfigurationError("MAIL_USERNAME and MAIL_PASSWORD must be configured together.")
        parsed_name, parsed_email = parseaddr(from_email)
        if not parsed_email or not _EMAIL_RE.fullmatch(parsed_email) or parsed_email != from_email:
            raise MailConfigurationError("MAIL_FROM_EMAIL must be a valid email address.")
        if not from_name or any(ch in from_name for ch in "\r\n\x00"):
            raise MailConfigurationError("MAIL_FROM_NAME must be non-empty and cannot contain line breaks.")
        if not frontend_url:
            raise MailConfigurationError("FRONTEND_URL is required to build account links.")
        parts = urlsplit(frontend_url)
        if parts.scheme not in {"http", "https"} or not parts.netloc or parts.username or parts.password or parts.query or parts.fragment:
            raise MailConfigurationError("FRONTEND_URL must be an http(s) origin without credentials, query, or fragment.")
        if environment == "production" and parts.scheme != "https":
            raise MailConfigurationError("FRONTEND_URL must use https in production.")
        if environment != "production" and parts.hostname in {"0.0.0.0", "::"}:
            raise MailConfigurationError("FRONTEND_URL must be reachable by the email recipient.")
        for label, path in (("INVITATION_ACCEPT_PATH", invite_path), ("PASSWORD_RESET_PATH", reset_path)):
            if not path.startswith("/") or path.startswith("//") or any(ch in path for ch in "\r\n\x00?#"):
                raise MailConfigurationError(f"{label} must be an absolute application path beginning with one slash.")
        try:
            timeout = float(raw_timeout)
        except ValueError as exc:
            raise MailConfigurationError("MAIL_TIMEOUT_SECONDS must be a positive number.") from exc
        if not 0 < timeout <= 120:
            raise MailConfigurationError("MAIL_TIMEOUT_SECONDS must be greater than zero and at most 120.")
        return cls(provider, host, port, username, password, security, from_email, from_name,
                   timeout, frontend_url, invite_path, reset_path, environment,
                   str(values.get("ANZMA_SUPPORT_EMAIL", "")).strip())


# ---------------------------------------------------------------- cors
def load_cors_origins(environ: Mapping[str, str] | None = None, log: logging.Logger | None = None) -> tuple[str, ...]:
    """Exact valid HTTP(S) origins; invalid entries are ignored with a warning."""
    values = _env(environ)
    sink = logger if log is None else log
    result: list[str] = []
    for raw in values.get("ANZMA_CORS_ALLOWED_ORIGINS", "").split(","):
        origin = raw.strip()
        if not origin:
            continue
        try:
            parsed = urlsplit(origin)
            valid = ("*" not in origin and parsed.scheme in {"http", "https"} and bool(parsed.hostname)
                     and parsed.username is None and parsed.password is None and parsed.path == ""
                     and not parsed.query and not parsed.fragment and "?" not in origin and "#" not in origin
                     and not any(ch.isspace() for ch in origin) and not parsed.netloc.endswith(":"))
            port = parsed.port
            if port is not None and not 1 <= port <= 65535:
                valid = False
            if valid:
                hostname = parsed.hostname.lower()
                host = f"[{hostname}]" if ":" in hostname else hostname
                if port is not None and port != (80 if parsed.scheme == "http" else 443):
                    host += f":{port}"
                origin = f"{parsed.scheme.lower()}://{host}"
        except ValueError:
            valid = False
        if not valid:
            sink.warning("Ignoring invalid origin in ANZMA_CORS_ALLOWED_ORIGINS.")
            continue
        if origin not in result:
            result.append(origin)
    return tuple(result)


# ---------------------------------------------------------------- freshness
@dataclass(frozen=True)
class SourceLivenessConfig:
    silence_multiplier: int = 3
    mass_stale_min_series: int = 3
    mass_stale_percent: int = 50

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "SourceLivenessConfig":
        v = _env(environ)
        percent = _positive_int(v, "ANZMA_MASS_STALE_PERCENT", 50, _warn_once)
        if percent > 100:
            _warn_once("ANZMA_MASS_STALE_PERCENT", 50)
            percent = 50
        return cls(silence_multiplier=_positive_int(v, "ANZMA_SOURCE_SILENCE_MULTIPLIER", 3, _warn_once),
                   mass_stale_min_series=_positive_int(v, "ANZMA_MASS_STALE_MIN_SERIES", 3, _warn_once),
                   mass_stale_percent=percent)


def snapshot_max_age_seconds(environ: Mapping[str, str] | None = None) -> int:
    """Maximum age for a job snapshot (three default 60-second passes)."""
    def warn(name: str, default: int) -> None:
        global _WARNED_INVALID
        if not _WARNED_INVALID:
            _FRESHNESS_LOG.warning("Invalid ANZMA_FRESHNESS_SNAPSHOT_MAX_AGE; using safe default 180 seconds.")
            _WARNED_INVALID = True
    return _positive_int(_env(environ), "ANZMA_FRESHNESS_SNAPSHOT_MAX_AGE", 180, warn)


@dataclass(frozen=True)
class FreshnessSettings:
    snapshot_max_age: int = 180
    source_liveness: SourceLivenessConfig = SourceLivenessConfig()


# ---------------------------------------------------------------- loops, chat, analytics, connectors
@dataclass(frozen=True)
class LoopSettings:
    detect_interval: int = 60        # seconds between automatic detection runs
    alert_poll_interval: int = 3     # seconds between checks for new alerts


CHAT_MODES = ("router", "conversation")


@dataclass(frozen=True)
class ChatSettings:
    use_llm_default: bool = True
    # CHAT_MODE: "router" = the original keyword/tool-router chat (default, also the instant rollback);
    # "conversation" = the model writes the reply from verified tool results (conversational-assistant spec, Phase 1)
    mode: str = "router"


def load_chat_settings(environ: Mapping[str, str] | None = None) -> ChatSettings:
    v = _env(environ)
    mode = (v.get("CHAT_MODE", "router") or "router").strip().lower()
    if mode not in CHAT_MODES:
        raise InvalidSetting(f"CHAT_MODE must be one of: {', '.join(CHAT_MODES)}.")
    return ChatSettings(v.get("CHAT_USE_LLM", "true").lower() == "true", mode)


COVERAGE_FILE_ENV = "ANZMA_COVERAGE_ATTESTATIONS_FILE"


@dataclass(frozen=True)
class AnalyticsSettings:
    coverage_attestations_file: str = ""


def load_coverage_attestations_file(environ: Mapping[str, str] | None = None) -> str:
    return (_env(environ).get(COVERAGE_FILE_ENV) or "").strip()


@dataclass(frozen=True)
class ConnectorSettings:
    allowed_origins: frozenset = frozenset()
    allow_http_origins: frozenset = frozenset()
    state_dir: str = "/var/lib/anzma-connectors"
    core_url: str = "http://127.0.0.1:8000"
    encryption_key: str = field(default="", repr=False)
    encryption_key_id: str = "v1"
    runner_url: str = ""    # connector runner base URL (internal network only); empty = not configured
    runner_secret: str = field(default="", repr=False)    # shared service secret, sent as X-Anzma-Runner-Secret
    runner_timeout_seconds: int = 15    # Core-side hard deadline, above the runner's own 10 s
    runner_ca_file: str = ""    # optional CA bundle for an internal https runner
    # The connector RUNTIME's operator surface (guided connection setup: configuration is saved by Core, the test runs in the runtime).
    runtime_url: str = ""    # empty = not configured: connections can be saved but not tested
    runtime_token: str = field(default="", repr=False)    # the runtime's operator bearer token (never logged, never returned)
    runtime_ca_file: str = ""    # optional CA bundle for an https runtime operator surface
    runtime_timeout_seconds: int = 40    # Core-side hard deadline, above the runtime's own 25 s probe deadline


def _origins(raw: str) -> frozenset:
    return frozenset(item.strip().rstrip("/") for item in raw.split(",") if item.strip())


def _runner_url(v: Mapping[str, str]) -> str:
    """The runner base URL, or "" (= not configured, the setup test answers 503) when it is unsafe or malformed.

    Needs http(s), a host, no userinfo/query/fragment/path. Plain http only for a loopback host or a host listed in
    ANZMA_RUNNER_ALLOW_HTTP_HOSTS (e.g. the compose-internal ``runner``); the value is never logged.
    """
    raw = v.get("ANZMA_RUNNER_URL", "").strip()
    if not raw:
        return ""
    reason = None
    try:
        p = urlsplit(raw)
        host = (p.hostname or "").lower()
        _ = p.port
        allowed = {h.strip().lower() for h in v.get("ANZMA_RUNNER_ALLOW_HTTP_HOSTS", "").split(",") if h.strip()}
        loopback = host == "localhost" or (host.replace(".", "").isdigit() and host.startswith("127.")) or host == "::1"
        if (p.scheme not in ("http", "https") or not host or p.username is not None or p.password is not None
                or p.query or p.fragment or p.path not in ("", "/") or raw.endswith("?") or "#" in raw):
            reason = "must be an http(s) URL with a host and no credentials, path, query or fragment"
        elif p.scheme == "http" and not (loopback or host in allowed):
            reason = "plain http needs a loopback host or a host listed in ANZMA_RUNNER_ALLOW_HTTP_HOSTS"
    except ValueError:
        reason = "is not a valid URL"
    if reason:
        if reason not in _WARNED:
            _WARNED.add(reason)
            logger.warning("ANZMA_RUNNER_URL ignored, the connector runner is treated as not configured: %s", reason)
        return ""
    return raw.rstrip("/")


def _runtime_url(v: Mapping[str, str]) -> str:
    """The runtime operator base URL, or "" (= not configured) when unsafe or malformed. Same rule as the runner URL: http(s) with a host and
    nothing else; plain http only for loopback or a host listed in ANZMA_RUNTIME_OPERATOR_ALLOW_HTTP_HOSTS. The value is never logged."""
    raw = v.get("ANZMA_RUNTIME_OPERATOR_URL", "").strip()
    if not raw:
        return ""
    reason = None
    try:
        p = urlsplit(raw)
        host = (p.hostname or "").lower()
        _ = p.port
        allowed = {h.strip().lower() for h in v.get("ANZMA_RUNTIME_OPERATOR_ALLOW_HTTP_HOSTS", "").split(",") if h.strip()}
        loopback = host == "localhost" or (host.replace(".", "").isdigit() and host.startswith("127.")) or host == "::1"
        if (p.scheme not in ("http", "https") or not host or p.username is not None or p.password is not None
                or p.query or p.fragment or p.path not in ("", "/") or raw.endswith("?") or "#" in raw):
            reason = "must be an http(s) URL with a host and no credentials, path, query or fragment"
        elif p.scheme == "http" and not (loopback or host in allowed):
            reason = "plain http needs a loopback host or a host listed in ANZMA_RUNTIME_OPERATOR_ALLOW_HTTP_HOSTS"
    except ValueError:
        reason = "is not a valid URL"
    if reason:
        key = "runtime:" + reason
        if key not in _WARNED:
            _WARNED.add(key)
            logger.warning("ANZMA_RUNTIME_OPERATOR_URL ignored, the connector runtime is treated as not configured: %s", reason)
        return ""
    return raw.rstrip("/")


def _runtime_token(v: Mapping[str, str]) -> str:
    token = v.get("ANZMA_RUNTIME_OPERATOR_TOKEN", "")
    if token and (len(token) < 32 or not token.isascii()):
        if "runtime-token" not in _WARNED:
            _WARNED.add("runtime-token")
            logger.warning("ANZMA_RUNTIME_OPERATOR_TOKEN ignored: it must be ASCII and at least 32 characters")
        return ""
    return token


def _runner_secret(v: Mapping[str, str]) -> str:
    secret = v.get("ANZMA_RUNNER_SECRET", "")
    if secret and (len(secret) < 16 or not secret.isascii()):
        if "secret" not in _WARNED:
            _WARNED.add("secret")
            logger.warning("ANZMA_RUNNER_SECRET ignored: it must be ASCII and at least 16 characters")
        return ""
    return secret


def load_connector_settings(environ: Mapping[str, str] | None = None) -> ConnectorSettings:
    v = _env(environ)
    return ConnectorSettings(
        allowed_origins=_origins(v.get("ANZMA_CONNECTOR_ALLOWED_ORIGINS", "")),
        allow_http_origins=_origins(v.get("ANZMA_CONNECTOR_ALLOW_HTTP_ORIGINS", "")),
        state_dir=v.get("ANZMA_CONNECTOR_STATE_DIR", "/var/lib/anzma-connectors"),
        core_url=v.get("ANZMA_CONNECTOR_CORE_URL", "http://127.0.0.1:8000"),
        encryption_key=v.get("ANZMA_CONNECTOR_ENCRYPTION_KEY", ""),
        encryption_key_id=v.get("ANZMA_CONNECTOR_ENCRYPTION_KEY_ID", "v1"),
        runner_url=_runner_url(v),
        runner_secret=_runner_secret(v),
        runner_ca_file=v.get("ANZMA_RUNNER_CA_FILE", "").strip(),
        runner_timeout_seconds=_ranged_int(v.get("ANZMA_RUNNER_TIMEOUT_SECONDS", "15"), 15, 11, 60),
        runtime_url=_runtime_url(v), runtime_token=_runtime_token(v), runtime_ca_file=v.get("ANZMA_RUNTIME_OPERATOR_CA_FILE", "").strip(),
        runtime_timeout_seconds=_ranged_int(v.get("ANZMA_RUNTIME_OPERATOR_TIMEOUT_SECONDS", "40"), 40, 30, 120))


_SOURCE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_INSTANCE_RE = re.compile(r"[a-z0-9][a-z0-9_.-]{0,63}")
_CONNECTOR_RE = re.compile(r"[a-z0-9][a-z0-9_.-]{0,127}")
DISCOVERY_MIN_TIMEOUT = 660    # the runtime walk limit default (600 s) + 60 s; Config cannot see the runtime's own setting


@dataclass(frozen=True)
class DiscoverySettings:
    """Link from Core's Discovery to the connector runtime. Empty ``runtime_url`` = discovery not configured."""
    runtime_url: str = ""
    token_file: str = field(default="", repr=False)    # a path, read by the gateway at each call; never the token itself
    source_map: tuple = ()                             # ((source_code, instance_id, connector_id), ...)
    timeout_seconds: int = 700
    accept_test_data: bool = False                     # test installs only; exactly "1" turns it on
    create_assets: bool = False                        # Core writes that cannot be undone; exactly "1" turns it on
    ca_file: str = ""                                  # private CA for https (ANZMA_RUNTIME_OPERATOR_CA_FILE); empty = system trust


def _discovery_url(raw: str) -> str:
    name = "ANZMA_DISCOVERY_RUNTIME_URL"
    try:
        p = urlsplit(raw)
        host = (p.hostname or "").lower()
        _ = p.port
    except ValueError:
        raise InvalidSetting(f"{name} is not a valid URL.") from None
    if (p.scheme not in ("http", "https") or not host or p.username is not None or p.password is not None
            or p.query or p.fragment or p.path not in ("", "/") or raw.endswith("?") or "#" in raw):
        raise InvalidSetting(f"{name} must be an http(s) URL with a host and no credentials, path, query or fragment.")
    if p.scheme == "http" and host not in ("127.0.0.1", "localhost", "::1"):
        raise InvalidSetting(f"{name} must use https unless the host is loopback.")
    return raw.rstrip("/")


def _discovery_map(raw: str) -> tuple:
    name = "ANZMA_DISCOVERY_SOURCE_MAP"
    if not raw:
        return ()
    entries = []
    for item in raw.split(","):
        source, _, rest = item.strip().partition("=")
        instance, _, connector = rest.partition("/")
        if not (_SOURCE_RE.fullmatch(source) and _INSTANCE_RE.fullmatch(instance) and _CONNECTOR_RE.fullmatch(connector)):
            raise InvalidSetting(f"{name} entries must be source=instance/connector_id.")
        entries.append((source, instance, connector))
    if len(entries) > 200 or len({e[0] for e in entries}) != len(entries) or len({e[1] for e in entries}) != len(entries):
        raise InvalidSetting(f"{name} allows at most 200 entries and no duplicate source or instance.")
    return tuple(entries)


def load_discovery_settings(environ: Mapping[str, str] | None = None) -> DiscoverySettings:
    """Invalid values raise InvalidSetting (a half-configured discovery must not look disabled); messages name only the variable."""
    v = _env(environ)
    url = v.get("ANZMA_DISCOVERY_RUNTIME_URL", "").strip()
    token_file = v.get("ANZMA_DISCOVERY_TOKEN_FILE", "").strip()
    source_map = _discovery_map(v.get("ANZMA_DISCOVERY_SOURCE_MAP", "").strip())
    test_data = v.get("ANZMA_DISCOVERY_ACCEPT_TEST_DATA", "") == "1"
    create = v.get("ANZMA_DISCOVERY_CREATE_ASSETS", "") == "1"
    try:
        timeout = int(v.get("ANZMA_DISCOVERY_TIMEOUT_SECONDS", "700"))
    except ValueError:
        timeout = 0
    if not 660 <= timeout <= 3700:
        raise InvalidSetting(f"ANZMA_DISCOVERY_TIMEOUT_SECONDS must be an integer from {DISCOVERY_MIN_TIMEOUT} "
                             "(runtime walk limit 600 s + 60 s) to 3700.")
    if not url:
        if token_file or source_map:
            raise InvalidSetting("ANZMA_DISCOVERY_RUNTIME_URL is required when the other discovery settings are set.")
        return DiscoverySettings(timeout_seconds=timeout, accept_test_data=test_data, create_assets=create)
    if not token_file:
        raise InvalidSetting("ANZMA_DISCOVERY_TOKEN_FILE is required when ANZMA_DISCOVERY_RUNTIME_URL is set.")
    return DiscoverySettings(_discovery_url(url), token_file, source_map, timeout, test_data, create,
                             ca_file=v.get("ANZMA_RUNTIME_OPERATOR_CA_FILE", "").strip())


# ---------------------------------------------------------------- the whole object
@dataclass(frozen=True)
class Settings:
    """Mail is not part of it: ``MailSettings.from_env`` validates when a message is sent, so the app starts without SMTP.
    Module flags (C4) are an empty slot: no field exists for them yet."""
    db: DbSettings
    model: ModelSettings
    auth: AuthSettings
    login: LoginSettings
    rate_limit: RateLimits
    cors: tuple[str, ...]
    freshness: FreshnessSettings
    loops: LoopSettings
    chat: ChatSettings
    analytics: AnalyticsSettings
    connectors: ConnectorSettings
    discovery: DiscoverySettings


def load_settings(environ: Mapping[str, str] | None = None) -> Settings:
    v = _env(environ)
    return Settings(
        db=load_db_settings(v), model=load_model_settings(v), auth=load_auth_settings(v),
        login=LoginSettings.from_env(v),
        rate_limit=RateLimits(RateLimitSettings.from_env(v), load_login_rate_limit(v), load_account_link_rate_limit(v)),
        cors=load_cors_origins(v),
        freshness=FreshnessSettings(snapshot_max_age_seconds(v), SourceLivenessConfig.from_env(v)),
        loops=LoopSettings(_strict_int(v, "DETECT_INTERVAL", "60"), _strict_int(v, "ALERT_POLL_INTERVAL", "3")),
        chat=load_chat_settings(v),
        analytics=AnalyticsSettings(load_coverage_attestations_file(v)),
        connectors=load_connector_settings(v), discovery=load_discovery_settings(v))
