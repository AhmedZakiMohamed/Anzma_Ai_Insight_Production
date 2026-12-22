"""Contract of the Dashboards box (api.py): the real implementation over fakes (no database, no network) and the fake in
tests/fakes/dashboards.py. Pins what the HTTP edges and the shell rely on: typed errors and their HTTP mapping, the scope rules
moved out of Analytics (G-70/O1), the equipment-health shape, plain-data health, SYSTEM_TO_UI ownership (G-88), and that the
box reaches the database only through the DB box api (database_api, the Container). The KPI SQL is unchanged and is covered by
the existing tests and the characterisation goldens."""
import inspect
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # tests/ (for fakes.*)
from app.api import frontend_api  # noqa: E402  (the HTTP edge of this box, for the wire test)
from app.boxes.analytics.api import AnalyticsAuthorizationError, AnalyticsBuildingNotFound, AnalyticsDataUnavailable  # noqa: E402
from app.boxes.dashboards import api  # noqa: E402
from app.boxes.db.api import DbUnavailable  # noqa: E402
from app.boxes.identity.impl.rbac import Authorization, Scope  # noqa: E402
from fakes.alerts import FakeAlerts  # noqa: E402
from fakes.dashboards import FakeDashboards  # noqa: E402
from fakes.discovery import FakeDiscovery  # noqa: E402
from fakes.identity import FakeIdentity  # noqa: E402
from fakes.db import FakeDb  # noqa: E402

SECRET = "hunter2"
TABLES = ("buildings", "assets", "event_records", "telemetry_records", "incidents")
T = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
ROW = {"asset_id": 7, "name": "AHU-1", "system": "HVAC", "building": "North", "floor": 1, "zone": "N", "status": "OK",
       "reason": "r", "events": 2, "faults": 0, "warnings": 0, "criticals": 0, "active_criticals": 0, "last_seen": T}
CCTV_ONLY = Authorization(51, "c@x", frozenset({"dashboard.view"}), (Scope(11, "CCTV"),))
DB = "app.boxes.dashboards.impl.box.database_api"


def analytics(result=None, fail_with=None):
    def equipment_health(hours, **kw):
        if fail_with is not None:
            raise fail_with
        return result
    return SimpleNamespace(equipment_health=equipment_health)


def real(analytics_box=None, db=None, ids=None):
    return api.dashboards_box(db or FakeDb(rows=[{t: "x" for t in TABLES}]), analytics_box or analytics(), FakeIdentity(ids=ids), FakeDiscovery())


# ---- the contract itself ----
def test_contract_version_and_protocol_shape():
    assert api.CONTRACT_VERSION == "2.3.0"
    shape = {n: list(inspect.signature(getattr(api.DashboardsAPI, n)).parameters)
             for n in ("filter_options", "summary", "overview", "trends", "equipment_health", "estate_overview", "estate_tree", "estate_nodes", "health")}
    assert shape == {"filter_options": ["self", "authorization"],
                     "summary": ["self", "system_type", "building_id", "start_time", "end_time", "authorization"],
                     "overview": ["self", "hours", "system_code", "building_code", "authorization"],
                     "trends": ["self", "hours", "system_code", "building_code", "authorization"],
                     "equipment_health": ["self", "hours", "system_code", "building_code", "authorization"],
                     "estate_overview": ["self", "sources", "all_buildings"],
                     "estate_tree": ["self", "sources", "all_buildings"],
                     "estate_nodes": ["self", "source", "kind", "limit", "offset", "all_buildings"],
                     "health": ["self"]}
    assert issubclass(api.DashboardsBuildingNotFound, api.DashboardsInvalid) and issubclass(api.DashboardsInvalid, ValueError)
    assert issubclass(api.DashboardsNoData, api.DashboardsInvalid)        # the summary route has always answered 400 for it
    assert api.DashboardsUnavailable.retryable is True and api.DashboardsAuthorizationError("X", "m").code == "X"


def test_system_names_are_owned_here_and_alerts_no_longer_exports_them():
    from app.boxes.alerts import api as alerts_api
    assert api.SYSTEM_TO_UI["NETWORKING"] == "NETWORK" and api.SYSTEM_FROM_UI["NETWORK"] == "NETWORKING"
    assert api.SYSTEM_FROM_UI["NETWORKING"] == "NETWORKING"
    assert not hasattr(alerts_api, "SYSTEM_TO_UI")


@pytest.mark.parametrize("box", [real(), FakeDashboards()])
def test_health_is_plain_data_and_never_raises(box):
    h = box.health()
    assert isinstance(h, dict) and (h["box"], h["status"], h["contract_version"]) == ("dashboards", "ok", api.CONTRACT_VERSION)
    assert set(h["checks"][0]) == {"name", "ok", "latency_ms", "message"}


def test_health_down_names_the_failure_type_only():
    h = real(db=FakeDb(down=True)).health()
    assert h["status"] == "down" and h["checks"][0]["message"] == "DbUnavailable"
    h = real(db=FakeDb(rows=[{**{t: "x" for t in TABLES}, "incidents": None}])).health()
    assert h["status"] == "down" and h["checks"][0]["message"] == "required tables missing"


def test_fake_keeps_the_hours_rule():
    with pytest.raises(api.DashboardsInvalid):
        FakeDashboards().overview(0)


# ---- the moved scope rules ----
def test_scoped_user_gets_only_its_building_and_systems():
    with mock.patch(f"{DB}.get_dashboard_overview", return_value={"ok": 1}) as read:
        assert real(ids={"B-A": 11}).overview(24, system_code="CCTV", building_code="B-A", authorization=CCTV_ONLY) == {"ok": 1}
    read.assert_called_once_with(24, "CCTV", "B-A", allowed_systems=("CCTV",))


def test_out_of_scope_pair_is_refused_before_any_read():
    with mock.patch(f"{DB}.get_dashboard_trends") as read:
        with pytest.raises(api.DashboardsAuthorizationError) as e:
            real(ids={"B-B": 12}).trends(24, system_code="CCTV", building_code="B-B", authorization=CCTV_ONLY)
    assert e.value.code == "DASHBOARD_SCOPE_DENIED"
    read.assert_not_called()


def test_unknown_building_and_empty_scope_and_unrestricted_user():
    with pytest.raises(api.DashboardsBuildingNotFound, match="Unknown building_code: NOPE."):
        real().overview(24, building_code="NOPE", authorization=CCTV_ONLY)
    with pytest.raises(api.DashboardsAuthorizationError) as e:
        real().overview(24, authorization=Authorization(1, "n@x", frozenset(), ()))
    assert e.value.code == "DASHBOARD_SCOPE_DENIED"
    everyone = Authorization(2, "a@x", frozenset(), (Scope(None, None),))
    with mock.patch(f"{DB}.get_dashboard_overview", return_value={}) as read:
        real().overview(24, system_code="HVAC", building_code="B", authorization=everyone)
        real().overview(24)                                                    # auth off
    assert [c.kwargs for c in read.call_args_list] == [{"allowed_systems": None}] * 2


def test_database_and_domain_failures_become_typed_errors_without_driver_text():
    with mock.patch(f"{DB}.get_dashboard_overview", side_effect=DbUnavailable(f"password={SECRET}")):
        with pytest.raises(api.DashboardsUnavailable) as e:
            real().overview(24)
    assert SECRET not in str(e.value) and e.value.message == "Database unavailable"
    with mock.patch(f"{DB}.get_dashboard_summary", side_effect=frontend_error("NoDataError", "no data")):   # summary still says so (400)
        with pytest.raises(api.DashboardsNoData, match="no data"):
            real().summary()
    with mock.patch(f"{DB}.get_dashboard_summary", side_effect=frontend_error("DashboardError", "bad time")):
        with pytest.raises(api.DashboardsInvalid, match="bad time") as e:
            real().summary()
    assert not isinstance(e.value, api.DashboardsNoData)


def frontend_error(name, message):
    from app.boxes.db import api as database_api
    return getattr(database_api, name)(message)


# ---- equipment health ----
def test_equipment_health_shapes_and_sorts_rows():
    rows = [dict(ROW, asset_id=1, name="B", status="OK"), dict(ROW, asset_id=2, name="A", status="CRITICAL", last_seen=None)]
    out = real(analytics({"start": T, "last": T, "items": rows})).equipment_health(24, system_code="HVAC")
    assert out["window"] == {"from": "2026-12-03T12:00:00Z", "to": "2026-12-03T12:00:00Z", "hours": 24}
    assert [(i["name"], i["system_type"], i["last_seen"]) for i in out["items"]] == [
        ("A", "HVAC", None), ("B", "HVAC", "2026-12-03T12:00:00Z")]


@pytest.mark.parametrize("raised, expected", [
    (AnalyticsAuthorizationError("BUILDING_SCOPE_REQUIRED", "Select one"), api.DashboardsAuthorizationError),
    (AnalyticsBuildingNotFound("Unknown building_code: X."), api.DashboardsBuildingNotFound),
    (DbUnavailable(f"password={SECRET}"), api.DashboardsUnavailable),
    (ValueError("hours must be between 1 and 168."), api.DashboardsInvalid)])
def test_equipment_health_maps_analytics_errors(raised, expected):
    with pytest.raises(expected) as e:
        real(analytics(fail_with=raised)).equipment_health(24)
    assert SECRET not in str(e.value)
    if expected is api.DashboardsAuthorizationError:
        assert e.value.code == "BUILDING_SCOPE_REQUIRED"


# ---- the HTTP edge: same statuses and bodies as before ----
def _client(box, authz=None):
    app = FastAPI()

    @app.middleware("http")
    async def set_authz(request, call_next):
        request.state.authorization = authz
        return await call_next(request)

    app.include_router(frontend_api.create_router(FakeAlerts(), box))
    return TestClient(app)


@pytest.mark.parametrize("error, status, body", [
    (api.DashboardsAuthorizationError("DASHBOARD_SCOPE_DENIED", "no"), 403, {"detail": {"code": "DASHBOARD_SCOPE_DENIED", "message": "no"}}),
    (api.DashboardsBuildingNotFound("Unknown building_code: X."), 400, {"detail": "Unknown building_code: X."}),
    (api.DashboardsInvalid("hours must be between 1 and 168."), 400, {"detail": "hours must be between 1 and 168."}),
    (api.DashboardsUnavailable(), 503, {"detail": "Database unavailable"})])
@pytest.mark.parametrize("path", ["/dashboard/overview", "/dashboard/trends", "/dashboard/equipment-health"])
def test_wire_status_codes_and_bodies(path, error, status, body):
    r = _client(FakeDashboards(fail_with=error)).get(path)
    assert (r.status_code, r.json()) == (status, body)


# ---- empty site (2.0.0): no telemetry and no events is 200 with window null, a database failure stays 503 ----
EMPTY_OVERVIEW = {"window": None, "systems": [], "kpis": [], "incident_bars": []}
EMPTY_EQUIPMENT = {"window": None, "items": []}


def _empty_trends(bucket_minutes):
    return {"window": None, "bucket_minutes": bucket_minutes, "buckets": [], "events_by_system": {}, "hvac_avg_temp": [],
            "bandwidth_avg": [], "bandwidth_peak": [], "bandwidth_unit": "%", "access_granted": None, "access_denied": None,
            "top_assets": {"labels": [], "values": []}}


def test_empty_site_answers_empty_payloads_not_an_error():
    no_data = frontend_error("NoDataError", "The database has no telemetry or events.")
    with mock.patch(f"{DB}.get_dashboard_overview", side_effect=no_data):
        assert real().overview(24) == EMPTY_OVERVIEW
    with mock.patch(f"{DB}.get_dashboard_trends", side_effect=no_data):
        assert real().trends(24) == _empty_trends(60)
        assert real().trends(168)["bucket_minutes"] == 420     # the populated path's formula
    empty = AnalyticsDataUnavailable("The database has no telemetry or events.")
    assert real(analytics(fail_with=empty)).equipment_health(24) == EMPTY_EQUIPMENT


def test_empty_site_does_not_hide_a_denied_scope_or_a_database_failure():
    no_data = frontend_error("NoDataError", "no data")
    with mock.patch(f"{DB}.get_dashboard_overview", side_effect=no_data):
        with pytest.raises(api.DashboardsAuthorizationError):
            real().overview(24, authorization=Authorization(1, "n@x", frozenset(), ()))
    with mock.patch(f"{DB}.get_dashboard_trends", side_effect=DbUnavailable("down")):
        with pytest.raises(api.DashboardsUnavailable):
            real().trends(24)


@pytest.mark.parametrize("path, body", [("/dashboard/overview", EMPTY_OVERVIEW), ("/dashboard/trends", _empty_trends(60)),
                                        ("/dashboard/equipment-health", EMPTY_EQUIPMENT)])
def test_wire_empty_site_is_200_with_window_null(path, body):
    key = {"/dashboard/overview": "overview", "/dashboard/trends": "trends", "/dashboard/equipment-health": "equipment"}[path]
    r = _client(FakeDashboards(**{key: body})).get(path)
    assert (r.status_code, r.json()) == (200, body)


def test_wire_passes_arguments_and_translates_page_names():
    fake = FakeDashboards()
    r = _client(fake, CCTV_ONLY).get("/dashboard/overview", params={"hours": 12, "system_type": "NETWORK", "building": "B1"})
    assert r.status_code == 200
    assert fake.calls == [("overview", (12,), {"system_code": "NETWORKING", "building_code": "B1", "authorization": CCTV_ONLY})]
    r = _client(fake).get("/dashboard/trends", params={"system_type": "BOGUS"})
    assert r.status_code == 400 and r.json()["detail"].startswith("Unknown system_type. Allowed:")


def test_shell_builds_the_dashboards_box_and_reports_its_health():
    from app.shell import container as shell
    from fakes.analytics import FakeAnalytics
    from fakes.config import FakeConfig
    from fakes.model import FakeModel
    rows = [{t: "x" for t in TABLES}]
    c = shell.build_container(overrides={"config": FakeConfig(), "db": FakeDb(rows=rows), "model": FakeModel(),
                                         "analytics": FakeAnalytics()})
    assert c.dashboards.health()["box"] == "dashboards" and c.health()["dashboards"].status == "ok"
    assert shell.build_container(overrides={"config": FakeConfig(), "db": FakeDb(), "model": FakeModel(),
                                            "dashboards": FakeDashboards(down=True)}).health()["dashboards"].status == "down"


# ---- G-5: summary and the caller's scope ----
def _summary_reply():
    return {"filters": {"system_type": "HVAC", "building_id": 11, "start_time": "S", "end_time_exclusive": "E",
                        "data_start": "S", "data_end_exclusive": "E"}, "kpis": {"k": 1}}


HVAC_11 = Authorization(61, "h@x", frozenset({"dashboard.view"}), (Scope(11, "HVAC"),))


def _summary(auth, **kw):
    with mock.patch(f"{DB}.get_dashboard_summary", return_value=_summary_reply()) as q:
        return real().summary(system_type="HVAC", building_id=11, authorization=auth, **kw), q


def test_summary_auth_off_and_unrestricted_are_unchanged():
    for auth in (None, Authorization(2, "a@x", frozenset(), (Scope(None, None),))):
        result, q = _summary(auth)
        assert result == _summary_reply()
        q.assert_called_once_with(system_type="HVAC", building_id=11, start_time=None, end_time=None)


def test_summary_scoped_caller_gets_no_global_extent_and_no_defaulted_times():
    result, _ = _summary(HVAC_11)
    assert result["filters"] == {"system_type": "HVAC", "building_id": 11, "start_time": None, "end_time_exclusive": None,
                                 "data_start": None, "data_end_exclusive": None}
    assert result["kpis"] == {"k": 1}


def test_summary_scoped_caller_explicit_times_are_echoed_as_given():
    result, q = _summary(HVAC_11, start_time="S", end_time="E")
    assert result["filters"]["start_time"] == "S" and result["filters"]["end_time_exclusive"] == "E"
    assert result["filters"]["data_start"] is None and result["filters"]["data_end_exclusive"] is None
    result, _ = _summary(HVAC_11, start_time="S")
    assert result["filters"]["start_time"] == "S" and result["filters"]["end_time_exclusive"] is None


def test_summary_scoped_caller_outside_scope_is_denied_before_any_read():
    with mock.patch(f"{DB}.get_dashboard_summary") as q:
        for building, system in ((12, "HVAC"), (11, "CCTV"), (None, "HVAC"), (11, None)):
            with pytest.raises(api.DashboardsAuthorizationError) as e:
                real().summary(system_type=system, building_id=building, authorization=HVAC_11)
            assert e.value.code == "DASHBOARD_SCOPE_DENIED" and str(e.value) == "The requested dashboard scope is not allowed."
    q.assert_not_called()


def test_db_filter_options_on_an_empty_site_have_null_extent():
    from app.boxes.db.impl import dashboard_core as core

    class Conn:
        def execute(self, sql, *a):
            return iter([])

    with mock.patch.object(core, "_data_extent", side_effect=core.NoDataError("none")):
        out = core.get_filter_options(Conn())
    assert out == {"systems": [], "buildings": [], "data_start": None, "data_end_exclusive": None}
