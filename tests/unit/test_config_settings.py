"""Config box (step 7): defaults equal the old readers, .env cannot switch auth off, auth-off warning, import-time check.

Every test passes a mapping or a temp file; the process environment is only touched by the subprocess tests, which get
their own explicit environment.
"""
import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.boxes.config import api
from app.boxes.config.impl import dotenv_filter

REPO = Path(__file__).resolve().parents[2]


def test_defaults_equal_the_values_the_old_code_used():
    s = api.load_settings({})
    # db: main.py / security.py (password empty), dashboard_core_pg keeps its own fallback, boxes/analytics/impl/readonly (via the DB box) omits it if unset
    assert (s.db.host, s.db.port, s.db.dbname, s.db.user, s.db.password, s.db.driver) == \
        ("localhost", "5432", "anzma", "postgres", None, "")
    assert s.db.connect_kwargs()["password"] == ""
    # model: ollama_provider.from_env / ai_explainer
    assert (s.model.host, s.model.model, s.model.timeout) == ("http://localhost:11434", "qwen2.5:3b", 120)
    assert s.model.provider == "ollama"   # MODEL_PROVIDER (step 10, new; default = the only provider there was)
    # auth: main.py:58, security.py, account_tokens.py, auth_service.AuthSettings
    assert (s.auth.disabled, s.auth.environment, s.auth.cookie_secure, s.auth.legacy_token_enabled, s.auth.api_token,
            s.auth.password_reset_token_minutes, s.auth.invitation_token_hours) == (False, "development", False, True, "", 30, 72)
    assert (s.login.max_failures, s.login.lock_minutes, s.login.session_hours, s.login.touch_seconds) == (5, 15, 8, 60)
    # rate limits: rate_limit.py (60/10), auth_api login (30/10), account link (10/5)
    assert (s.rate_limit.ingest, s.rate_limit.login, s.rate_limit.account_link) == (
        api.RateLimitSettings(60, 10), api.RateLimitSettings(30, 10), api.RateLimitSettings(10, 5))
    assert s.cors == ()
    # freshness: config/freshness_api.py (180), config/source_liveness.py (3, 3, 50)
    assert (s.freshness.snapshot_max_age, s.freshness.source_liveness) == (180, api.SourceLivenessConfig(3, 3, 50))
    assert (s.loops.detect_interval, s.loops.alert_poll_interval) == (60, 3)        # main.py:935-936
    assert s.chat.use_llm_default is True                                            # main.py:494
    assert s.analytics.coverage_attestations_file == ""                              # production_coverage.py
    c = s.connectors                                                                  # connector_*_api.py
    assert (c.allowed_origins, c.allow_http_origins, c.state_dir, c.core_url, c.encryption_key, c.encryption_key_id) == \
        (frozenset(), frozenset(), "/var/lib/anzma-connectors", "http://127.0.0.1:8000", "", "v1")


def test_representative_mapping_and_secrets_stay_out_of_repr():
    s = api.load_settings({
        "PGHOST": "db", "PGPORT": "18001", "PGDATABASE": "d", "PGUSER": "u", "PGPASSWORD": "pw-secret", "ANZMA_DRIVER": "PSYCOPG",
        "OLLAMA_HOST": "http://m:1/", "OLLAMA_MODEL": "x", "OLLAMA_TIMEOUT": "9",
        "ANZMA_ENVIRONMENT": " Production ", "ANZMA_COOKIE_SECURE": "yes", "ANZMA_LEGACY_TOKEN_ENABLED": "off",
        "ANZMA_API_TOKEN": "tok-secret", "ANZMA_INVITATION_TOKEN_HOURS": "10", "ANZMA_PASSWORD_RESET_TOKEN_MINUTES": "0",
        "ANZMA_SESSION_HOURS": "12", "ANZMA_CORS_ALLOWED_ORIGINS": "https://UI.example:443, *",
        "ANZMA_FRESHNESS_SNAPSHOT_MAX_AGE": "90", "ANZMA_MASS_STALE_PERCENT": "80",
        "DETECT_INTERVAL": "5", "CHAT_USE_LLM": "False",
        "ANZMA_CONNECTOR_ALLOWED_ORIGINS": "https://a/ , https://b", "ANZMA_CONNECTOR_ENCRYPTION_KEY": "key-secret"})
    assert (s.db.host, s.db.port, s.db.password, s.db.driver) == ("db", "18001", "pw-secret", "psycopg")
    assert (s.model.host, s.model.timeout) == ("http://m:1/", 9)
    assert (s.auth.environment, s.auth.cookie_secure, s.auth.legacy_token_enabled, s.auth.invitation_token_hours,
            s.auth.password_reset_token_minutes) == ("production", True, False, 10, 30)
    assert s.login.session_hours == 12 and s.cors == ("https://ui.example",)
    assert (s.freshness.snapshot_max_age, s.freshness.source_liveness.mass_stale_percent) == (90, 80)
    assert (s.loops.detect_interval, s.chat.use_llm_default) == (5, False)
    assert s.connectors.allowed_origins == {"https://a", "https://b"}
    text = repr(s)
    for secret in ("pw-secret", "tok-secret", "key-secret"):
        assert secret not in text


def test_invalid_integer_setting_is_a_typed_value_error():
    with pytest.raises(api.InvalidSetting):
        api.load_settings({"DETECT_INTERVAL": "soon"})


def test_mail_settings_are_validated_on_demand_not_at_startup():
    api.load_settings({})   # no SMTP settings: fine
    with pytest.raises(api.MailConfigurationError):
        api.MailSettings.from_env({})


# --------------------------------------------------------------- .env cannot switch auth off
def _dotenv(tmp_path, text):
    path = tmp_path / ".env"
    path.write_text(text, encoding="utf-8")
    return str(path)


def test_dotenv_ignores_auth_disabled_and_warns_but_loads_other_keys(tmp_path, caplog):
    path = _dotenv(tmp_path, "PGHOST=from-file\nANZMA_AUTH_DISABLED=true\nexport anzma_auth_disabled=1\nMAIL_HOST=smtp\n")
    environ = {"PGHOST": "already-set"}
    with caplog.at_level(logging.WARNING, logger="anzma.config"):
        ignored = dotenv_filter.load_dotenv_file(path, environ)
    assert ignored == ["ANZMA_AUTH_DISABLED", "anzma_auth_disabled"]
    assert environ == {"PGHOST": "already-set", "MAIL_HOST": "smtp"}   # existing variables still win; others load as before
    assert sum("Ignored" in r.message for r in caplog.records) == 2
    assert "true" not in caplog.text and api.load_settings(environ).auth.disabled is False


def test_process_environment_can_still_switch_auth_off(tmp_path):
    path = _dotenv(tmp_path, "ANZMA_AUTH_DISABLED=false\n")
    environ = {"ANZMA_AUTH_DISABLED": "true", "ANZMA_ENVIRONMENT": "local"}
    dotenv_filter.load_dotenv_file(path, environ)
    assert api.load_settings(environ).auth.disabled is True


def test_auth_off_warning_text_names_the_environment_and_is_absent_when_auth_is_on():
    assert api.auth_off_warning(api.load_settings({}).auth) is None
    text = api.auth_off_warning(api.load_settings({"ANZMA_AUTH_DISABLED": "true", "ANZMA_ENVIRONMENT": "local"}).auth)
    assert "SECURITY WARNING" in text and "OFF" in text and "ANZMA_ENVIRONMENT=local" in text


def test_security_rules_are_unchanged():
    ok = {"ANZMA_AUTH_DISABLED": "true", "ANZMA_ENVIRONMENT": "local"}
    api.validate_security(api.load_settings(ok).auth)
    for env in ({"ANZMA_AUTH_DISABLED": "true"}, {"ANZMA_AUTH_DISABLED": "true", "ANZMA_ENVIRONMENT": "production"},
                {"ANZMA_ENVIRONMENT": "production"},
                {"ANZMA_ENVIRONMENT": "production", "ANZMA_COOKIE_SECURE": "true", "ANZMA_API_TOKEN": "short"}):
        with pytest.raises(api.InsecureConfiguration):
            api.validate_security(api.load_settings(env).auth)


def _import_app(extra):
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "SYSTEMROOT", "TEMP", "TMP", "PYTHONPATH")}
    env.update(extra)
    return subprocess.run([sys.executable, "-c", "import app.main"], cwd=REPO, env=env, capture_output=True,
                          text=True, timeout=120)


def test_importing_the_app_fails_when_auth_is_off_outside_local():
    r = _import_app({"ANZMA_AUTH_DISABLED": "true", "ANZMA_ENVIRONMENT": "development"})
    assert r.returncode != 0 and "ANZMA_AUTH_DISABLED=true is allowed only" in r.stderr


def test_importing_the_app_in_local_with_auth_off_logs_the_warning_and_works():
    r = _import_app({"ANZMA_AUTH_DISABLED": "true", "ANZMA_ENVIRONMENT": "local"})
    assert r.returncode == 0, r.stderr
    assert "SECURITY WARNING" in r.stderr and "ANZMA_ENVIRONMENT=local" in r.stderr


def test_importing_the_app_with_safe_settings_is_silent_about_auth():
    r = _import_app({"ANZMA_ENVIRONMENT": "development"})
    assert r.returncode == 0, r.stderr
    assert "SECURITY WARNING" not in r.stderr


def test_no_secret_value_appears_in_repr_or_str_of_settings():
    """G-38: OLLAMA_HOST may carry user:pass@; G-39 (open): asdict()/vars() still hold the plain values."""
    secrets = {"PGPASSWORD": "pw-s3cret", "ANZMA_API_TOKEN": "tok-s3cret" * 4, "ANZMA_CONNECTOR_ENCRYPTION_KEY": "key-s3cret",
               "OLLAMA_HOST": "http://olu:olp-s3cret@ollama:11434"}
    s = api.load_settings(dict(secrets, ANZMA_ENVIRONMENT="development"))
    for text in (repr(s), str(s), repr(s.model), repr(s.db), repr(s.auth), repr(s.connectors)):
        for value in ("pw-s3cret", "tok-s3cret", "key-s3cret", "olp-s3cret", "olu:"):
            assert value not in text, value
    assert "ollama:11434" in repr(s.model) and s.model.host == secrets["OLLAMA_HOST"]   # redacted only for display
    for url, shown in (("user:pw@h:1", "***@h:1"), ("https://a@h/x", "https://***@h/x"), ("http://h:1", "http://h:1")):
        assert repr(api.ModelSettings(host=url)) == f"ModelSettings(host={shown!r}, model='qwen2.5:3b', timeout=120)"


def test_day2_connect_is_pinned_to_psycopg2_without_a_timeout_whatever_anzma_driver_says(monkeypatch):
    from app import main
    seen = {}

    class Box:
        def __init__(self, settings):
            seen["driver"] = settings.driver

        def connection(self, **kw):
            seen["kw"] = kw

    monkeypatch.setenv("ANZMA_DRIVER", "psycopg")
    monkeypatch.setattr("app.shell.container.db_box", Box)
    main.container.operational_db.connection()
    assert seen == {"driver": "psycopg2", "kw": {"connect_timeout": 0}}


def test_db_settings_carry_the_environment_and_an_unset_password_stays_none():
    """G-42: the DB box decides on these two fields (fails closed unless the environment is exactly 'local')."""
    for env, expected in ((None, "development"), ("local", "local"), (" Production ", "production")):
        s = api.config_box({} if env is None else {"ANZMA_ENVIRONMENT": env}).db()
        assert (s.password, s.environment) == (None, expected)


def test_unset_password_fails_closed_through_the_real_box_unless_local():
    import pytest
    from app.boxes.db.api import db_box
    for env in ("development", "production"):
        with pytest.raises(api.MissingSecret) as err:
            db_box(api.config_box({"ANZMA_ENVIRONMENT": env}).db()).dashboard_connection()
        assert isinstance(err.value, api.ConfigError) and "PGPASSWORD" in err.value.message


def test_dotenv_cannot_set_environment_local_but_can_set_stricter_values(tmp_path):
    for text in ("ANZMA_ENVIRONMENT=local\n", "export ANZMA_ENVIRONMENT= Local \n"):
        environ = {}
        assert dotenv_filter.load_dotenv_file(_dotenv(tmp_path, text), environ) != [] and environ == {}
    environ = {}
    assert dotenv_filter.load_dotenv_file(_dotenv(tmp_path, "ANZMA_ENVIRONMENT=production\n"), environ) == []
    assert environ == {"ANZMA_ENVIRONMENT": "production"}
