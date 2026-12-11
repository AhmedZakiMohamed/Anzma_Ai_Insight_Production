"""Contract of the DB box slice 1 (api.py): the real implementation with fake drivers (no connection), and the fake."""
import inspect
import logging
import sys
from dataclasses import replace
from pathlib import Path

import psycopg
import psycopg.rows
import psycopg2
import psycopg2.extras
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # tests/ (for fakes.db)
from app.boxes.config.api import ConfigError, DbSettings, MissingSecret  # noqa: E402
from app.boxes.db import api  # noqa: E402
from app.boxes.db.impl import provider as impl  # noqa: E402
from fakes.db import FakeConnection, FakeDb  # noqa: E402

SECRET = "hunter2"
SETTINGS = DbSettings(host="h", port="18001", dbname="d", user="u", password=SECRET, driver="")


class _Recorder:
    """Stands in for a driver's connect(): records the call, returns a fake connection or raises."""

    def __init__(self, fail_with=None):
        self.calls, self.conns, self.fail_with = [], [], fail_with

    def __call__(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        if self.fail_with:
            raise self.fail_with
        self.conns.append(FakeConnection([{"x": 1}]))
        return self.conns[-1]


@pytest.fixture
def drivers(monkeypatch):
    rec2, rec3 = _Recorder(), _Recorder()
    monkeypatch.setattr(psycopg2, "connect", rec2)
    monkeypatch.setattr(psycopg, "connect", rec3)
    return rec2, rec3


@pytest.fixture(params=["real", "fake"])
def db(request, drivers):
    return api.db_box(SETTINGS) if request.param == "real" else FakeDb(rows=[{"x": 1}])


@pytest.fixture(params=["real", "fake"])
def down_db(request, drivers):
    rec2, rec3 = drivers
    if request.param == "fake":
        return FakeDb(down=True)
    rec2.fail_with = psycopg2.OperationalError(f"password={SECRET}")
    rec3.fail_with = psycopg.OperationalError(f"password={SECRET}")
    return api.db_box(SETTINGS)


def test_contract_version_and_protocol_shape():
    assert api.CONTRACT_VERSION == "2.3.0"
    conn = inspect.signature(api.ConnectionProvider.connection).parameters
    assert list(conn) == ["self", "connect_timeout"] and conn["connect_timeout"].default == 5
    ro = inspect.signature(api.ConnectionProvider.readonly_cursor).parameters
    assert list(ro) == ["self", "statement_timeout_ms"] and ro["statement_timeout_ms"].default == 15_000
    assert list(inspect.signature(api.DbAPI.health).parameters) == ["self"]


def test_connection_gives_a_usable_connection(db):
    conn = db.connection(connect_timeout=2)
    with conn.cursor() as cur:
        cur.execute("SELECT 1")
        assert cur.fetchone() == {"x": 1}
    conn.close()


def test_unreachable_database_is_a_typed_error_without_driver_text(down_db, caplog):
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(api.DbUnavailable) as err:
            down_db.connection()
    assert isinstance(err.value, RuntimeError) and (err.value.code, err.value.retryable) == ("DB_UNAVAILABLE", True)
    assert SECRET not in str(err.value) and SECRET not in err.value.message
    assert SECRET not in caplog.text


def test_readonly_cursor_yields_a_cursor_and_rejects_a_bad_timeout(db):
    with db.readonly_cursor(1000) as cur:
        cur.execute("SELECT 1")
        assert cur.fetchone() == {"x": 1}
    with pytest.raises(ValueError):
        with db.readonly_cursor(0):
            pass


def test_dashboard_connection_is_a_connection(db):
    db.dashboard_connection().close()


def test_health_is_plain_data_and_never_raises(db):
    h = db.health()
    assert isinstance(h, dict) and (h["box"], h["status"]) == ("db", "ok") and h["checks"][0]["ok"]


def test_health_down_names_only_the_failure_type(down_db):
    h = down_db.health()
    assert h["status"] == "down" and not h["checks"][0]["ok"] and SECRET not in repr(h)


# ---- real implementation only: what is sent to the drivers (identical to the code it replaced) ----
def test_real_connection_uses_psycopg2_first_with_dict_rows_and_timeout(drivers):
    rec2, rec3 = drivers
    api.db_box(SETTINGS).connection()
    (args, kw), = rec2.calls
    assert args == ("",) and not rec3.calls
    assert kw["cursor_factory"] is psycopg2.extras.RealDictCursor
    assert (kw["host"], kw["port"], kw["dbname"], kw["user"], kw["password"], kw["connect_timeout"]) == \
        ("h", "18001", "d", "u", SECRET, 5)


def test_real_connection_driver_can_be_forced_and_gets_dict_row(drivers):
    rec2, rec3 = drivers
    api.db_box(replace(SETTINGS, driver="psycopg")).connection(connect_timeout=0)
    assert not rec2.calls
    (_, kw), = rec3.calls
    assert kw["connect_timeout"] == 0 and kw["row_factory"] is psycopg.rows.dict_row


def test_real_readonly_cursor_is_read_only_with_timeout_and_rolled_back(drivers):
    _, rec3 = drivers
    with api.db_box(SETTINGS).readonly_cursor(2500):
        conn = rec3.conns[0]
        assert conn.read_only and not conn.closed
    (_, kw), = rec3.calls
    assert kw["options"] == "-c statement_timeout=2500" and kw["row_factory"] is psycopg.rows.dict_row
    assert conn.rolled_back and conn.closed
    assert ("SET TIME ZONE 'UTC'", None) in conn.cursor_obj.executed


def test_real_unset_password_is_omitted_for_readonly_and_for_dashboard_only_in_local(drivers, caplog):
    _, rec3 = drivers
    unset = replace(SETTINGS, password=None, environment="local")
    with api.db_box(unset).readonly_cursor():
        pass
    assert "password" not in rec3.calls[0][1]
    with caplog.at_level(logging.WARNING, logger="anzma.db"):
        api.db_box(unset).dashboard_connection()
    assert "password" not in rec3.calls[1][1] and "change-me" not in repr(rec3.calls)    # G-42: no hard-coded default
    assert "PGPASSWORD is not set" in caplog.text
    assert ("SET TIME ZONE 'UTC'", None) in rec3.conns[1].cursor_obj.executed


@pytest.mark.parametrize("environment", ["development", "production", "staging", ""])
def test_real_unset_password_fails_closed_outside_local_before_any_connect(drivers, environment):
    _, rec3 = drivers
    unset = replace(SETTINGS, password=None, environment=environment)
    with pytest.raises(MissingSecret) as err:
        api.db_box(unset).dashboard_connection()
    assert not rec3.calls and err.value.code == "CONFIG_MISSING_SECRET"
    assert isinstance(err.value, ConfigError)
    assert "PGPASSWORD" in err.value.message and SECRET not in err.value.message


def test_real_readonly_and_dashboard_connect_errors_are_typed_without_driver_text(drivers, caplog):
    _, rec3 = drivers
    rec3.fail_with = psycopg.OperationalError(f"host=secret-host password={SECRET}")
    for call in (lambda: api.db_box(SETTINGS).dashboard_connection(),
                 lambda: api.db_box(SETTINGS).readonly_cursor().__enter__()):
        with pytest.raises(api.DbUnavailable) as err:
            call()
        assert "secret-host" not in str(err.value) and SECRET not in str(err.value)
    assert SECRET not in caplog.text and "secret-host" not in caplog.text
    with pytest.raises(ValueError):                      # the timeout check still comes first
        api.db_box(SETTINGS).readonly_cursor(0).__enter__()


def test_real_driver_errors_other_than_operational_pass_through_unchanged(drivers):
    rec2, _ = drivers
    rec2.fail_with = psycopg2.ProgrammingError("bad")
    with pytest.raises(psycopg2.ProgrammingError):
        api.db_box(SETTINGS).connection()


def test_operational_errors_cover_both_drivers():
    assert psycopg2.OperationalError in impl.OPERATIONAL_ERRORS and psycopg.OperationalError in impl.OPERATIONAL_ERRORS


@pytest.mark.parametrize("password", [None, "", "   "])
@pytest.mark.parametrize("path", ["connection", "readonly", "dashboard", "startup"])
def test_every_path_fails_closed_on_unset_or_blank_password_outside_local(drivers, path, password):
    rec2, rec3 = drivers
    box = api.db_box(replace(SETTINGS, password=password, environment="development"))
    call = {"connection": box.connection, "readonly": lambda: box.readonly_cursor().__enter__(),
            "dashboard": box.dashboard_connection, "startup": box.require_password}[path]
    with pytest.raises(MissingSecret) as err:
        call()
    assert not rec2.calls and not rec3.calls and "PGPASSWORD" in err.value.message


@pytest.mark.parametrize("path", ["connection", "readonly", "dashboard"])
def test_every_path_warns_but_connects_in_local_without_password(drivers, caplog, path):
    box = api.db_box(replace(SETTINGS, password="  ", environment="local"))
    with caplog.at_level(logging.WARNING, logger="anzma.db"):
        if path == "readonly":
            with box.readonly_cursor():
                pass
        else:
            getattr(box, "connection" if path == "connection" else "dashboard_connection")()
    assert "PGPASSWORD is not set" in caplog.text


# ---- step 20, slice 1: cursor functions for the Alerts box (they run on the caller's cursor, never commit) ----
from datetime import datetime, timedelta, timezone  # noqa: E402

from fakes.db import FakeCursor  # noqa: E402

ALERT_ROW = {"id": 7, "rule_id": "R", "detection_method": "rule", "severity": "high", "asset_id": 1, "title": "t",
             "summary": "s", "first_ts": None, "last_ts": None, "detected_ts": None, "evidence": {}, "status": "open",
             "incident_id": None, "explanation": None, "explanation_source": None}


def test_get_alert_returns_api_shape_or_none():
    cur = FakeCursor([ALERT_ROW])
    got = api.get_alert(cur, 7)
    assert (got["severity"], got["detection_method"], got["status"]) == ("HIGH", "RULE", "OPEN")
    assert cur.executed[0][1] == (7,) and "FROM alerts WHERE alert_id=%s" in cur.executed[0][0]
    assert api.get_alert(FakeCursor(), 9) is None


def test_get_asset_and_latest_ts():
    row = {"id": 1, "name": "n", "system": "NETWORKING", "location_id": 2, "zone": "z"}
    assert api.get_asset(FakeCursor([row]), 1)["system_type"] == "NETWORK"
    assert api.get_asset(FakeCursor(), 1) is None
    now = datetime.now(timezone.utc)
    assert api.latest_ts(FakeCursor([{"t": now}])) == now


def test_store_alerts_returns_new_ids_and_skips_conflicts():
    a = {"rule_id": "R", "detection_method": "RULE", "severity": "HIGH", "asset_id": 1, "title": "t", "summary": "s",
         "first_ts": 1, "last_ts": 2, "detected_ts": 3, "evidence": {"k": 1}}
    cur = FakeCursor([{"alert_id": 5}])
    assert api.store_alerts(cur, [a]) == [5]
    sql, params = cur.executed[0]
    assert "ON CONFLICT (rule_id, asset_id, first_ts) DO NOTHING" in sql and params[1:3] == ("rule", "high")
    assert api.store_alerts(FakeCursor(), [a]) == []     # conflict: no row returned


def test_save_explanation_stores_only_llm_or_fallback():
    cur = FakeCursor()
    assert api.save_explanation(cur, 3, {"ai_source": "llm"}) is True
    assert cur.executed[0][1][1:] == ("ollama", 3)
    assert api.save_explanation(cur, 3, {"ai_source": "rules"}) is False and len(cur.executed) == 1


def test_enum_to_db_lowercases_text_only():
    assert api.enum_to_db("HIGH") == "high" and api.enum_to_db(None) is None


def test_load_context_reads_assets_events_and_telemetry_with_the_window_as_parameters():
    end = datetime(2026, 1, 8, tzinfo=timezone.utc)
    cur = FakeCursor()
    got = api.load_context(cur, end, 3)
    assert got["assets"] == {} and got["ev"] == {} and got["end"] == end
    assert len(cur.executed) == 3 and cur.executed[1][1][1] == end and cur.executed[2][1] == cur.executed[1][1]
    assert cur.executed[1][1][0] == end - timedelta(days=3)


def test_slice3_public_names_are_the_box_functions_and_old_modules_are_gone():
    for name in ("get_building_id", "get_building_codes", "get_dashboard_filter_options", "get_dashboard_summary",
                 "get_dashboard_overview", "get_dashboard_trends", "check_ready", "get_latest_alert_cursor",
                 "get_alerts_after", "get_alert_scope_map", "get_alert_detail", "get_alert_page",
                 "get_source_liveness_page", "get_freshness_page", "get_data_gap_page", "get_equipment_health_data",
                 "open_readonly", "asset_status_rows", "format_ts", "core_dashboard_summary", "load_context", "guard"):
        assert callable(getattr(api, name)), name
    assert issubclass(api.NoDataError, api.DashboardError) and api.EquipmentHealthData
    for gone in ("app.adapters.database.db_adapter", "app.services.database_api", "app.repositories.dashboard_core_pg"):
        with pytest.raises(ImportError):
            __import__(gone)


def test_connect_is_looked_up_per_call_and_passes_arguments(monkeypatch):
    from app.boxes.db.impl import connection
    seen = []
    monkeypatch.setattr(connection, "connect", lambda timeout=5, **kw: seen.append((timeout, kw)) or "conn")
    assert api.connect(3, host="h") == "conn" and seen == [(3, {"host": "h"})]


def test_stored_reads_open_their_connection_in_the_box_and_map_driver_loss(monkeypatch, caplog):
    from app.boxes.db.impl import connection
    row_conn = FakeConnection([{"building_id": 11}])
    monkeypatch.setattr(connection, "connect", lambda *a, **k: row_conn)
    assert api.get_building_id("BLD-A") == 11

    def lost(*a, **k):
        raise psycopg2.OperationalError("host=secret-host password=hunter2")
    monkeypatch.setattr(connection, "connect", lost)
    with caplog.at_level(logging.WARNING, logger="anzma.db"), pytest.raises(api.DbUnavailable):
        api.check_ready()
    assert "hunter2" not in caplog.text and "secret-host" not in caplog.text


def test_guard_turns_driver_errors_into_db_unavailable(caplog):
    @api.guard
    def lost():
        raise psycopg2.OperationalError("host=secret-host password=hunter2")

    with caplog.at_level(logging.WARNING, logger="anzma.db"), pytest.raises(api.DbUnavailable):
        lost()
    assert "hunter2" not in caplog.text and "secret-host" not in caplog.text and "OperationalError" in caplog.text

    @api.guard
    def other():
        raise ValueError("not a driver error")
    with pytest.raises(ValueError):
        other()


def test_store_alerts_legacy_deletes_window_then_bulk_inserts_with_json(monkeypatch):
    calls = []
    monkeypatch.setattr(psycopg2.extras, "execute_values", lambda cur, sql, rows: calls.append((sql, rows)))
    a = {"rule_id": "R", "detection_method": "RULE", "severity": "HIGH", "asset_id": 1, "title": "t", "summary": "s",
         "first_ts": 1, "last_ts": 2, "detected_ts": 3, "evidence": {"k": 1}}
    cur = FakeCursor()
    assert api.store_alerts_legacy(cur, [a], "s", "e") == 1
    assert cur.executed == [("DELETE FROM alerts WHERE first_ts > %s AND first_ts <= %s", ("s", "e"))]
    assert "VALUES %s" in calls[0][0] and isinstance(calls[0][1][0][-1], psycopg2.extras.Json)
    assert api.store_alerts_legacy(FakeCursor(), [], "s", "e") == 0 and len(calls) == 1
