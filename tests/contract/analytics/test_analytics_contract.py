"""Contract of the Analytics box (api.py): the real implementation over a fake DB (no connection is ever made) and the fake in
tests/fakes/analytics.py. Tools, envelopes and the evidence check are covered by their own unit tests (moved with the code,
unchanged); this file pins what other boxes may rely on. The HTTP edge (analytics_api) is driven with the real box."""
import inspect
import json
import sys
from datetime import date
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # tests/ (for fakes.*)
from app.api import analytics_api  # noqa: E402  (the HTTP edge of this box)
from app.boxes.analytics import api  # noqa: E402
from app.boxes.analytics.impl.box import AnalyticsImpl  # noqa: E402
from app.boxes.analytics.impl.tools.registry import ToolRegistry  # noqa: E402
from app.boxes.db.api import DbUnavailable  # noqa: E402
from app.boxes.identity.impl.rbac import Authorization, Scope  # noqa: E402
from fakes import wire_shapes  # noqa: E402
from fakes.analytics import FakeAnalytics  # noqa: E402
from fakes.db import FakeDb  # noqa: E402

GOLDEN = Path(__file__).resolve().parents[2] / "characterisation" / "golden"
SECRET = "hunter2"
TABLES = {"buildings": 1, "assets": 1, "event_records": 1, "telemetry_records": 1}
D1, D2 = date(2026, 11, 1), date(2026, 11, 2)


def real(db=None):
    # own registry: the process-wide DEFAULT_REGISTRY must stay empty (tests/unit/test_default_tools_and_coverage.py)
    return AnalyticsImpl(db or FakeDb(rows=[TABLES]), api.CONTRACT_VERSION, registry=ToolRegistry())


@pytest.fixture(params=["real", "fake"])
def box(request):
    return real() if request.param == "real" else FakeAnalytics()


# ---- the contract itself ----
def test_contract_version_and_protocol_shape():
    assert api.CONTRACT_VERSION == "1.1.0"
    shape = {n: list(inspect.signature(getattr(api.AnalyticsAPI, n)).parameters)
             for n in ("execute", "equipment_health", "run_tool", "tool_names", "agent_tools", "alert_evidence",
                       "incident_evidence", "validate_envelope_evidence", "guard_tool_answer", "run_guarded_tool", "health")}
    assert shape == {
        "execute": ["self", "analysis", "start_date", "end_date", "building_code", "after_local", "systems",
                    "authorization", "cursor"],
        "equipment_health": ["self", "hours", "system_code", "building_code", "authorization"],
        "run_tool": ["self", "name", "args", "auth_context"],
        "tool_names": ["self"], "agent_tools": ["self"],
        "alert_evidence": ["self", "cur", "alert_id", "authorized_building_codes"],
        "incident_evidence": ["self", "cur", "incident_id", "authorized_building_codes"],
        "validate_envelope_evidence": ["self", "cur", "result", "authorized_building_codes", "require_read_only",
                                       "require_row_evidence"],
        "guard_tool_answer": ["self", "answer", "result", "cur", "presented", "expected_fingerprint",
                              "authorized_building_codes", "require_evidence", "check_temporal", "attempts"],
        "run_guarded_tool": ["self", "tool_name", "arguments", "cur", "answer_fn", "authorized_building_codes",
                             "require_evidence"],
        "health": ["self"]}


def test_both_implementations_have_every_protocol_method_with_the_same_parameters():
    for impl in (AnalyticsImpl, FakeAnalytics):
        for name in ("execute", "equipment_health", "run_tool", "tool_names", "agent_tools", "alert_evidence",
                     "incident_evidence", "health"):
            assert list(inspect.signature(getattr(impl, name)).parameters) == \
                list(inspect.signature(getattr(api.AnalyticsAPI, name)).parameters), (impl, name)


def test_typed_errors_keep_their_bases_and_carry_code_and_retryable():
    err = api.AnalyticsAuthorizationError("X", "msg")
    assert isinstance(err, PermissionError) and (err.code, err.message, err.retryable) == ("X", "msg", False)
    assert issubclass(api.AnalyticsBuildingNotFound, ValueError) and not api.AnalyticsBuildingNotFound.retryable
    assert issubclass(api.AnalyticsDataUnavailable, RuntimeError) and api.AnalyticsDataUnavailable.retryable
    assert api.ToolRegistryError.code == "TOOL_REGISTRY_ERROR"


# ---- behaviour both must show ----
def test_bad_input_is_a_value_error_on_both(box):
    with pytest.raises(ValueError, match="end_date"):
        box.execute("doors.after_hours", D2, D1)
    with pytest.raises(ValueError, match="unsupported analysis"):
        box.execute("nope", D1, D2)
    with pytest.raises(ValueError, match="hours"):
        box.equipment_health(0)
    with pytest.raises(ValueError, match="hours"):
        box.equipment_health(169)


def test_a_tool_call_without_a_trusted_context_is_a_refusal_envelope_on_both(box):
    env = box.run_tool("doors.after_hours", {"building": "B"}, None)
    assert isinstance(env, api.Envelope) and env.status.value == "CANNOT_COMPUTE" and not env.rows


def test_tool_names_are_the_three_registered_tools_sorted(box):
    assert box.tool_names() == ["devices.offline_frequency", "doors.after_hours", "maintenance.candidates"]
    assert len(box.agent_tools()) == 3


def test_health_is_plain_data_on_both(box):
    h = box.health()
    assert isinstance(h, dict) and h["box"] == "analytics" and h["status"] == "ok" and h["checks"][0]["ok"]
    assert set(h) == {"box", "status", "contract_version", "checks"} and h["contract_version"] == api.CONTRACT_VERSION
    assert set(h["checks"][0]) == {"name", "ok", "latency_ms", "message"}


# ---- the real box only ----
def test_health_reports_down_without_raising_and_names_only_the_type():
    missing = real(FakeDb(rows=[{**TABLES, "event_records": None}])).health()
    assert missing["status"] == "down" and missing["checks"][0]["message"] == "required tables missing"
    gone = real(FakeDb(down=True)).health()
    assert gone["status"] == "down" and gone["checks"][0]["message"] == "DbUnavailable" and SECRET not in repr(gone)
    broken = real(FakeDb(rows=[object()])).health()          # a malformed answer must not raise either
    assert broken["status"] == "down" and SECRET not in repr(broken)
    assert FakeAnalytics(down=True).health()["status"] == "down"


def test_authorization_is_checked_before_the_database_is_touched():
    db = FakeDb(down=True)                                    # any connection attempt would raise DbUnavailable
    authz = Authorization(8, "op@example.test", frozenset({"analytics.run"}), (Scope(3, "CCTV"),))
    with pytest.raises(api.AnalyticsAuthorizationError) as err:
        real(db).execute("devices.offline_frequency", D1, D2, authorization=authz)       # no building, not all buildings
    assert err.value.code == "BUILDING_SCOPE_REQUIRED" and db.opened == []
    with pytest.raises(api.AnalyticsAuthorizationError) as err:
        real(db).equipment_health(24, authorization=authz)
    assert err.value.code == "BUILDING_SCOPE_REQUIRED"


def test_the_box_opens_its_connection_through_the_db_box_at_call_time():
    db = FakeDb(down=True, rows=[TABLES])
    with pytest.raises(DbUnavailable):
        real(db).execute("doors.after_hours", D1, D2)         # deployment-token mode: straight to the database
    db.down = False
    assert real(db).health()["status"] == "ok" and len(db.opened) == 1


def test_evidence_calls_use_the_callers_cursor_and_return_none_for_an_unknown_alert():
    conn = FakeDb(rows=[]).connection()
    cur = conn.cursor()
    assert real().alert_evidence(cur, 99) is None
    assert not hasattr(api, "alert_evidence") and not hasattr(api, "incident_evidence")   # G-70: module-level forms are gone
    assert "FROM alerts WHERE alert_id" in " ".join(cur.executed[0][0].split()) and len(cur.executed) == 1


def test_the_response_contract_constants_and_helpers_are_exported():
    assert (api.GROUNDING_SUPPORTED, api.NOT_VALIDATED, api.FAILED, api.SCOPE) == (
        "grounding_supported", "not_validated", "failed", "grounding")
    with pytest.raises(ValueError):
        api.standard_response(answer="a", evidence=[], references={}, model_used=None, tool_used="t", ai_source="rules",
                              data_sufficiency="complete", limitations=[],
                              validation={"status": api.GROUNDING_SUPPORTED, "checks_run": [], "errors": []})
    assert api.freshness_limitation(None) is None


# ---- HTTP edge: statuses and bodies are those of the characterised route ----
def client(box, db_errors=()):
    app = FastAPI()
    app.include_router(analytics_api.create_router(box, db_errors))
    return TestClient(app, raise_server_exceptions=False)


PAYLOAD = {"analysis": "doors.after_hours", "start_date": "2026-11-01", "end_date": "2026-11-02", "building_code": "B"}


def test_wire_date_order_error_equals_the_golden():
    golden = json.loads((GOLDEN / "POST_api_v1_analytics_execute.json").read_text(encoding="utf-8"))["validation-dates"]
    r = client(real()).post("/api/v1/analytics/execute", json={**PAYLOAD, "start_date": "2025-06-30", "end_date": "2025-06-01"})
    assert (r.status_code, r.json()) == (golden["status"], golden["body"])


@pytest.mark.parametrize("fail_with, status, body", [
    (api.AnalyticsAuthorizationError("ANALYSIS_SCOPE_DENIED", "denied"), 403,
     {"detail": {"code": "ANALYSIS_SCOPE_DENIED", "message": "denied"}}),
    (ValueError("building_code is not registered"), 422, {"detail": "building_code is not registered"}),
    (DbUnavailable(), 503, {"detail": "Analytics data is temporarily unavailable"}),
])
def test_wire_typed_errors_map_to_the_old_statuses_and_bodies(fail_with, status, body):
    r = client(FakeAnalytics(fail_with=fail_with), (DbUnavailable,)).post("/api/v1/analytics/execute", json=PAYLOAD)
    assert (r.status_code, r.json()) == (status, body)


def test_wire_success_passes_the_answer_of_the_box_through_unchanged():
    result = wire_shapes.analytics_result()
    fake = FakeAnalytics(result)
    r = client(fake).post("/api/v1/analytics/execute", json=PAYLOAD)
    assert r.status_code == 200 and r.json() == result
    assert fake.calls[0][2]["building_code"] == "B" and fake.calls[0][2]["systems"] is None
