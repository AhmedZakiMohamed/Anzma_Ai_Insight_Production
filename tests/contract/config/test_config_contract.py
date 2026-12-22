"""Contract of the Config box (api.py), run against the real implementation and the fake."""
import inspect
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # tests/ (for fakes.config)
from app.boxes.config import api  # noqa: E402
from fakes.config import FakeConfig  # noqa: E402


@pytest.fixture(params=["real", "fake"])
def box(request):
    return api.config_box({"ANZMA_ENVIRONMENT": "development"}) if request.param == "real" else FakeConfig()


def test_contract_version_and_protocol_shape():
    assert api.CONTRACT_VERSION == "2.4.0"
    assert list(inspect.signature(api.ConfigAPI.load_settings).parameters) == ["self", "environ"]
    assert list(inspect.signature(api.ConfigAPI.health).parameters) == ["self"]


def test_load_settings_returns_frozen_settings_with_every_section(box):
    s = box.load_settings()
    assert isinstance(s, api.Settings)
    for section in ("db", "model", "auth", "login", "rate_limit", "cors", "freshness", "loops", "chat",
                    "analytics", "connectors", "discovery"):
        assert hasattr(s, section)
    with pytest.raises(Exception):
        s.db = None


def test_health_is_plain_data(box):
    h = box.health()
    assert isinstance(h, dict) and h["box"] == "config" and h["contract_version"] == api.CONTRACT_VERSION
    assert h["status"] in {"ok", "degraded", "down"} and h["checks"]
    assert all(set(c) == {"name", "ok", "latency_ms", "message"} for c in h["checks"])


def test_real_box_reports_degraded_when_auth_is_off_and_down_when_invalid():
    off = api.config_box({"ANZMA_ENVIRONMENT": "local", "ANZMA_AUTH_DISABLED": "true"}).health()
    assert off["status"] == "degraded" and "OFF" in " ".join(c["message"] for c in off["checks"])
    bad = api.config_box({"ANZMA_ENVIRONMENT": "development", "ANZMA_AUTH_DISABLED": "true"}).health()
    assert bad["status"] == "down"
    broken = api.config_box({"OLLAMA_TIMEOUT": "soon"}).health()
    assert broken["status"] == "down"


def test_section_readers_equal_the_matching_part_of_load_settings(box):
    s = box.load_settings()
    assert box.db() == s.db and box.model() == s.model and box.auth() == s.auth
    assert box.connectors() == s.connectors and box.cors_origins() == s.cors
    assert box.login_rate_limit() == s.rate_limit.login and box.account_link_rate_limit() == s.rate_limit.account_link
    assert box.coverage_attestations_file() == s.analytics.coverage_attestations_file


def test_load_loaders_are_not_part_of_the_public_api():
    assert not [n for n in dir(api) if n.startswith("load_") and n not in {"load_settings", "load_dotenv_file", "load_process_dotenv"}]


def test_errors_are_typed():
    err = api.InvalidSetting("x")
    assert (err.code, err.retryable, err.message) == ("CONFIG_INVALID_SETTING", False, "x")
    assert issubclass(api.InsecureConfiguration, RuntimeError) and issubclass(api.MailConfigurationError, ValueError)
