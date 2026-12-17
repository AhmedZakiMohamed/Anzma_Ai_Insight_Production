"""The shell (app/shell): the Container builds with the fakes, aggregates box health, hands routers box APIs, and /health
and /ready keep their old bodies. No database is contacted (tests/unit/conftest.py blocks real connects)."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # tests/ (for fakes)
from app.boxes.config.api import load_settings  # noqa: E402
from app.shell import container as shell  # noqa: E402
from app.shell.health import BoxHealth, Check  # noqa: E402
from fakes.alerts import FakeAlerts  # noqa: E402
from fakes.analytics import FakeAnalytics  # noqa: E402
from fakes.config import FakeConfig  # noqa: E402
from fakes.dashboards import FakeDashboards  # noqa: E402
from fakes.db import FakeDb  # noqa: E402
from fakes.discovery import FakeDiscovery  # noqa: E402
from fakes.identity import FakeIdentity  # noqa: E402
from fakes.ingestion import FakeIngest  # noqa: E402
from fakes.model import FakeModel  # noqa: E402


def test_container_builds_with_fakes_and_aggregates_health():
    c = shell.build_container(overrides={"config": FakeConfig(), "db": FakeDb(), "model": FakeModel(),
                                         "ingestion": FakeIngest(), "analytics": FakeAnalytics(),
                                         "alerts": FakeAlerts(),
                                         "dashboards": FakeDashboards(), "identity": FakeIdentity(),
                                         "discovery": FakeDiscovery()})
    report = c.health()
    assert set(report) == {"config", "db", "identity", "model", "ingestion", "analytics", "alerts", "chat", "dashboards", "discovery"}
    assert all(isinstance(h, BoxHealth) and h.status == "ok" and isinstance(h.checks[0], Check) for h in report.values())
    assert c.db is c.operational_db and c.settings == load_settings({})


def test_real_ingestion_box_is_built_over_the_operational_db_and_reports_down_with_it():
    c = shell.build_container(overrides={"config": FakeConfig(), "db": FakeDb(down=True), "model": FakeModel()})
    assert c.ingest.db is c.operational_db and c.ingest.limiter.settings == c.settings.rate_limit.ingest
    h = c.health()["ingestion"]
    assert h.status == "down" and h.checks[0].message == "DbUnavailable"


def test_a_down_box_is_reported_down_without_raising():
    report = shell.build_container(overrides={"config": FakeConfig(), "db": FakeDb(down=True),
                                              "model": FakeModel(down=True)}).health()
    assert report["db"].status == "down" and report["model"].status == "down" and report["config"].status == "ok"


def test_a_box_whose_health_raises_or_lies_is_reported_down():
    class Broken:
        def health(self):
            raise RuntimeError("password=hunter2")

    class Lies:
        def health(self):
            return {"box": "db", "status": "great", "contract_version": "9", "checks": []}

    c = shell.build_container(overrides={"config": FakeConfig(), "db": Broken(), "model": FakeModel()})
    assert c.health()["db"].status == "down" and "hunter2" not in repr(c.health())
    assert shell.build_container(overrides={"config": FakeConfig(), "db": Lies(), "model": FakeModel()}).health()["db"].status == "down"


def test_unknown_override_is_rejected():
    with pytest.raises(ValueError):
        shell.build_container(overrides={"nope": object()})


def test_real_container_reports_db_down_when_nothing_answers_and_leaks_nothing():
    report = shell.build_container(overrides={"config": FakeConfig(load_settings({"PGPASSWORD": "x"})),
                                              "model": FakeModel()}).health()
    assert report["db"].status == "down" and report["db"].checks[0].message == "RuntimeError"  # the blocked connect


def test_operational_db_is_psycopg2_without_timeout_and_reads_pg_settings_at_call_time(monkeypatch):
    seen = []

    class Box:
        def __init__(self, settings):
            seen.append(settings)

        def connection(self, **kw):
            seen.append(kw)

    monkeypatch.setenv("ANZMA_DRIVER", "psycopg")
    monkeypatch.setattr(shell, "db_box", Box)
    c = shell.build_container()
    monkeypatch.setenv("PGDATABASE", "changed_after_build")
    c.operational_db.connection()
    assert seen[0].driver == "psycopg2" and seen[0].dbname == "changed_after_build" and seen[1] == {"connect_timeout": 0}


def test_health_and_ready_bodies_are_unchanged(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main
    from app.boxes.db import api as database_api
    client = TestClient(main.api)
    health = client.get("/health")
    assert (health.status_code, health.content) == (200, b'{"status":"ok"}')
    monkeypatch.setattr(database_api, "check_ready", lambda: None)
    ready = client.get("/ready")
    assert (ready.status_code, ready.content) == (200, b'{"status":"ready","database":"up"}')


def test_main_gets_its_connection_and_settings_from_the_container():
    from app import main
    assert main.container.settings is main.api.state.live.container.settings
    assert isinstance(main.container.config.health(), dict)
    assert not hasattr(main, "model_provider")   # G-50: the Model box comes from the Container only


def test_real_model_box_is_built_once_from_settings_without_a_network_call():
    from app.boxes.model.impl.ollama import OllamaProvider
    c = shell.build_container(overrides={"config": FakeConfig(load_settings({"OLLAMA_HOST": "http://m:1/"})),
                                         "db": FakeDb()})
    assert isinstance(c.model, OllamaProvider) and c.model.host == "http://m:1" and c.model is c.model


def test_cors_origins_come_from_the_container_settings(monkeypatch):
    from app.shell.app import create_app
    monkeypatch.setenv("ANZMA_CORS_ALLOWED_ORIGINS", "https://ui.example, ftp://bad.example")
    c = shell.build_container(overrides={"db": FakeDb(), "model": FakeModel(),   # real Config: it reads the environment
                                         "ingestion": FakeIngest(), "analytics": FakeAnalytics(), "alerts": FakeAlerts(),
                                         "dashboards": FakeDashboards(), "identity": FakeIdentity()})
    assert c.settings.cors == ("https://ui.example",)
    monkeypatch.setenv("ANZMA_CORS_ALLOWED_ORIGINS", "https://other.example")   # read after the build: must not matter
    app = create_app(c)
    cors = next(m for m in app.user_middleware if m.cls.__name__ == "CORSMiddleware")
    assert list(cors.kwargs["allow_origins"]) == ["https://ui.example"]
    assert app.state.live.sio.eio.cors_allowed_origins == ["https://ui.example"]

# ---- G-71: the Analytics box reads its coverage attestations once, at build, from settings.analytics
def _settings_with_coverage(path):
    from dataclasses import replace
    from app.boxes.config.api import AnalyticsSettings
    return replace(load_settings({}), analytics=AnalyticsSettings(str(path)))


def _attestation_file(tmp_path, document):
    path = tmp_path / "coverage.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def test_analytics_loads_the_attestation_file_once_at_container_build_and_ignores_later_env(tmp_path, monkeypatch):
    from app.boxes.analytics.impl.tools import production_coverage as pc
    path = _attestation_file(tmp_path, {"attestations": []})
    calls = []
    real = pc.load_attestations
    monkeypatch.setattr(pc, "load_attestations", lambda p: calls.append(p) or real(p))
    c = shell.build_container(_settings_with_coverage(path), overrides={"config": FakeConfig(), "db": FakeDb(), "model": FakeModel()})
    assert len(calls) == 1                                           # at build ...
    c.analytics.tool_names(); c.analytics.tool_names()
    monkeypatch.setenv("ANZMA_COVERAGE_ATTESTATIONS_FILE", str(tmp_path / "other.json"))
    c.analytics.tool_names()
    assert len(calls) == 1                                           # ... and never again, whatever the environment says
    assert c.analytics.tool_names() == ["devices.offline_frequency", "doors.after_hours", "maintenance.candidates"]


@pytest.mark.parametrize("make", [lambda tmp: tmp / "missing.json", lambda tmp: _attestation_file(tmp, {"attestations": 1})])
def test_a_bad_attestation_file_fails_the_container_build_with_a_fixed_message(tmp_path, make):
    from app.boxes.analytics.impl.tools.production_coverage import CoverageConfigError
    path = make(tmp_path)
    with pytest.raises(CoverageConfigError) as err:
        shell.build_container(_settings_with_coverage(path), overrides={"config": FakeConfig(), "db": FakeDb(), "model": FakeModel()})
    assert str(path) not in str(err.value) and tmp_path.name not in str(err.value)


def test_analytics_box_built_without_settings_keeps_the_default_registry():
    from app.boxes.analytics.api import analytics_box
    from app.boxes.analytics.impl.tools.registry import DEFAULT_REGISTRY
    assert analytics_box(FakeDb()).registry is DEFAULT_REGISTRY and len(DEFAULT_REGISTRY) == 0
