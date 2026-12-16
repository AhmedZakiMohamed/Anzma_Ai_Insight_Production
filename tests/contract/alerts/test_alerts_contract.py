"""Contract of the Alerts box (api.py): the real implementation over a scripted fake database (no connection is ever made)
and the fake in tests/fakes/alerts.py must both keep the same typed errors, the same input rules, the same plain-data health
and the same per-delivery scope behaviour. The wire tests drive the real alerts_api router over the fake box and check the
HTTP mapping the old handlers of main.py had (status code and detail text per error). Stream replay and scope tests of the
old unit suite are unchanged."""
import asyncio
import inspect
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # tests/ (for fakes.*)
from app.api import alerts_api, ingestion_api  # noqa: E402  (the HTTP edges, for the wire test)
from app.boxes.alerts import api, errors  # noqa: E402
from app.boxes.alerts.impl import pipeline  # noqa: E402
from app.boxes.config.api import LoopSettings  # noqa: E402
from app.boxes.db.errors import DbUnavailable  # noqa: E402
from app.boxes.ingestion.api import EventConflict, EventInvalid, EventUnavailable  # noqa: E402
from app.boxes.db import api as database_api  # noqa: E402
from fakes import wire_shapes  # noqa: E402
from fakes.alerts import FakeAlerts  # noqa: E402
from fakes.db import FakeDb  # noqa: E402
from fakes.ingestion import FakeIngest  # noqa: E402

SECRET = "hunter2"
T0 = datetime(2026, 12, 1, 8, 0, tzinfo=timezone.utc)


# ---- a scripted database: fetchone() is answered by the last SQL executed, nothing is ever connected ----
class Cursor:
    def __init__(self, rules, log):
        self.rules, self.log, self.sql = rules, log, ""

    def execute(self, sql, params=None):
        self.sql = " ".join(sql.split())
        self.log.append(self.sql)

    def fetchone(self):
        for needle, row in self.rules:
            if needle in self.sql:
                return row
        return None

    def fetchall(self):
        return []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class Conn:
    def __init__(self, rules, log):
        self.cur, self.commits, self.closed = Cursor(rules, log), 0, False

    def cursor(self):
        return self.cur

    def commit(self):
        self.commits += 1

    def close(self):
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class ScriptedDb:
    def __init__(self, rules=()):
        self.rules, self.log, self.conns = list(rules), [], []

    def connection(self, *, connect_timeout: int = 5):
        self.conns.append(Conn(self.rules, self.log))
        return self.conns[-1]


def real(rules=(), db=None):
    return api.alerts_box(db or ScriptedDb(rules), model=None, analytics=None, loops=LoopSettings(60, 1))


def alert_row(alert_id=8):
    return {"id": alert_id, "rule_id": "HVAC_HIGH_TEMP", "detection_method": "threshold", "severity": "warning",
            "status": "open", "title": "High temperature", "summary": "fixture", "first_ts": T0, "last_ts": T0,
            "detected_ts": T0, "incident_id": None, "asset_id": 1, "asset_name": "AHU-1", "zone": "North",
            "system": "HVAC"}


class Sink:
    """The shell side of live delivery: sockets, the identity decision, and what was sent or revoked."""

    def __init__(self, decisions, sockets):
        self.decisions, self.sockets, self.sent, self.revoked = decisions, dict(sockets), [], []

    def decide(self, principal, building_id, system_code):
        return self.decisions[principal](building_id, system_code)

    async def send(self, sid, alert):
        self.sent.append((sid, alert["id"]))

    async def revoke(self, sid):
        self.revoked.append(sid)


# ---- the contract itself ----
def test_contract_version_and_protocol_shape():
    assert api.CONTRACT_VERSION == "1.0.0"
    shape = {n: list(inspect.signature(getattr(api.AlertsAPI, n)).parameters)
             for n in ("detect", "explain_alert", "explain_incident", "list_incidents", "get_incident", "incident_evidence",
                       "set_incident_status", "create_alert", "alert_page", "alert_detail", "alerts_after",
                       "latest_alert_cursor", "alert_scope_map", "deliver", "start_feed", "stop_feed", "health")}
    assert shape == {
        "detect": ["self", "hours"], "explain_alert": ["self", "alert_id", "use_llm", "persist"],
        "explain_incident": ["self", "incident_id", "use_llm"],
        "list_incidents": ["self", "status", "severity", "building_code", "system_type"],
        "get_incident": ["self", "incident_id"], "incident_evidence": ["self", "incident_id"],
        "set_incident_status": ["self", "incident_id", "status"],
        "create_alert": ["self", "rule_id", "asset_id", "severity", "summary", "title", "first_ts", "last_ts", "facts"],
        "alert_page": ["self", "limit", "offset", "severity", "system_code", "status", "building_code"],
        "alert_detail": ["self", "alert_id"], "alerts_after": ["self", "after_id", "limit"],
        "latest_alert_cursor": ["self"], "alert_scope_map": ["self", "alert_ids"],
        "deliver": ["self", "alerts", "scopes", "sink"], "start_feed": ["self", "sink"], "stop_feed": ["self"],
        "health": ["self"]}
    assert list(inspect.signature(api.alerts_box).parameters) == ["db", "model", "analytics", "loops"]


def test_typed_errors_keep_their_builtin_bases_and_safe_messages():
    assert issubclass(errors.AlertNotFound, LookupError) and issubclass(errors.IncidentNotFound, LookupError)
    for cls in (errors.UnknownBuilding, errors.UnknownRule, errors.UnknownAsset, errors.DuplicateAlert):
        assert issubclass(cls, ValueError) and issubclass(cls, errors.AlertsError)
    err = errors.UnknownRule("Unknown rule_id. Allowed: A.")
    assert (err.code, err.retryable, err.message, str(err)) == ("UNKNOWN_RULE", False, "Unknown rule_id. Allowed: A.",
                                                                "Unknown rule_id. Allowed: A.")


@pytest.fixture(params=["real", "fake"])
def box(request):
    if request.param == "real":
        return real([("FOR UPDATE", {"status": "resolved"})])      # an incident that is already resolved, id unknown elsewhere
    return FakeAlerts(incidents={7: {"id": 7, "status": "resolved"}})


def test_unknown_rule_is_refused_before_anything_is_stored(box):
    with pytest.raises(errors.UnknownRule) as err:
        box.create_alert(rule_id="NO_SUCH_RULE", asset_id=1, severity="INFO", summary="x", title=None,
                         first_ts=T0, last_ts=T0, facts={})
    assert err.value.message.startswith("Unknown rule_id. Allowed: ")
    if isinstance(box, FakeAlerts):
        assert not box.alerts
    else:
        assert box.db.conns == []          # no connection was even opened, as the old handler did


def test_unknown_incident_and_alert_are_typed_not_found_errors(box):
    with pytest.raises(errors.IncidentNotFound) as err:
        box.get_incident(99)
    assert err.value.message == "Incident not found"
    with pytest.raises(errors.IncidentNotFound):
        box.incident_evidence(99)
    with pytest.raises(errors.AlertNotFound) as err:
        box.explain_alert(99)
    assert err.value.message == "Alert not found"


def test_a_resolved_incident_cannot_move_and_an_unknown_one_is_a_lookup_error(box):
    with pytest.raises(ValueError, match="cannot move incident 7 from resolved to open"):
        box.set_incident_status(7, "open")
    if isinstance(box, FakeAlerts):
        with pytest.raises(LookupError):
            box.set_incident_status(99, "acknowledged")


def test_unknown_building_is_a_value_error_with_the_old_text_and_an_empty_code_is_passed_on(box):
    with pytest.raises(errors.UnknownBuilding) as err:
        box.list_incidents(building_code="NOPE")
    assert err.value.message == "Unknown building_code: NOPE."
    assert isinstance(box.list_incidents(building_code=""), list)


def test_health_is_plain_data_on_both():
    for box in (real([("to_regclass", {"alerts": 1, "incidents": 1})]), FakeAlerts()):
        h = box.health()
        assert isinstance(h, dict) and h["box"] == "alerts" and h["status"] == "ok" and h["checks"][0]["ok"]
        assert set(h) == {"box", "status", "contract_version", "checks"} and h["contract_version"] == "1.0.0"
        assert set(h["checks"][0]) == {"name", "ok", "latency_ms", "message"}


def test_health_reports_down_without_raising_and_names_only_the_type():
    for h in (real(db=FakeDb(down=True)).health(), real([("to_regclass", {"alerts": None, "incidents": 1})]).health(),
              FakeAlerts(down=True).health()):
        assert h["status"] == "down" and not h["checks"][0]["ok"] and SECRET not in repr(h)
    assert real(db=FakeDb(down=True)).health()["checks"][0]["message"] == "DbUnavailable"


# ---- per-delivery scope decision: each alert goes only to the sockets allowed to see its stored asset ----
@pytest.mark.parametrize("which", ["real", "fake"])
def test_deliver_sends_only_to_allowed_sockets_revokes_and_skips_alerts_without_scope(which):
    box = real() if which == "real" else FakeAlerts()
    sink = Sink({"cctv": lambda b, s: "allow" if (b, s) == (8, "CCTV") else "scope",
                 "svc": lambda b, s: "revoke", "down": lambda b, s: "unavailable"},
                {"svc": "svc", "u1": "cctv", "u2": "down"})
    alerts = [alert_row(91), alert_row(92), alert_row(93)]
    scopes = {91: {"building_id": 8, "system_code": "CCTV"}, 92: {"building_id": 8, "system_code": "HVAC"}}
    last = asyncio.run(box.deliver(alerts, scopes, sink))
    assert last == 93                                       # an alert with no scope is skipped but the cursor moves on
    assert sink.sent == [("u1", 91)]                        # allowed only; "scope" and "unavailable" send nothing
    assert sink.revoked == ["svc"] and "svc" not in sink.sockets   # revoke pops the socket and disconnects it
    assert asyncio.run(box.deliver([], {}, sink)) is None


def test_deliver_with_no_connections_still_reports_the_highest_alert_id():
    sink = Sink({}, {})
    assert asyncio.run(real().deliver([alert_row(5), alert_row(9), alert_row(7)], {5: {"building_id": 1,
                                       "system_code": "HVAC"}}, sink)) == 9 and sink.sent == []


# ---- real box only: delegation, commit points and the feed loop (database_api and the engines are stubbed) ----
def test_reads_delegate_to_the_db_box_with_the_same_arguments(monkeypatch):
    calls = []
    monkeypatch.setattr(database_api, "get_alerts_after", lambda *a: calls.append(("after", a)) or [])
    monkeypatch.setattr(database_api, "get_freshness_page", lambda *a: calls.append(("fresh", a)) or None)
    box = real()
    box.alerts_after(7)
    box.alerts_after(7, 51)
    box.freshness_page("B", None, None, None, None, 100, 0, True, "HVAC")
    assert calls == [("after", (7,)), ("after", (7, 51)), ("fresh", ("B", None, None, None, None, 100, 0, True, "HVAC"))]


def test_detect_with_no_data_returns_the_old_body_and_commits_once():
    db = ScriptedDb([("GREATEST", {"t": None})])
    result = real(db=db).detect(hours=6)
    assert result["as_of"] is None and result["new_alerts"] == 0 and "no telemetry" in result["limitations"][0]
    assert [c.commits for c in db.conns] == [1]


def test_create_alert_commits_once_and_a_duplicate_is_typed_and_not_committed(monkeypatch):
    rules = [("FROM assets a JOIN system_types", {"id": 1, "name": "AHU-1", "system": "HVAC", "location_id": 1, "zone": "N"})]
    stored = []
    monkeypatch.setattr(pipeline.da, "store_alerts", lambda cur, items: stored.append(items) or [5])
    monkeypatch.setattr(pipeline.inc, "assign_incidents", lambda cur: {"created": 1, "attached": 0})
    monkeypatch.setattr(pipeline.da, "get_alert", lambda cur, alert_id: {"id": alert_id})
    db = ScriptedDb(rules)
    out = real(db=db).create_alert(rule_id="HVAC_HIGH_TEMP", asset_id=1, severity="WARNING", summary="s", title=None,
                                   first_ts=T0, last_ts=T0, facts={"a": 1})
    assert out == {"id": 5} and db.conns[0].commits == 1
    item = stored[0][0]
    assert item["detection_method"] and item["evidence"]["source"] == "manual" and item["title"].endswith(" - AHU-1")
    monkeypatch.setattr(pipeline.da, "store_alerts", lambda cur, items: [])
    db = ScriptedDb(rules)
    with pytest.raises(errors.DuplicateAlert) as err:
        real(db=db).create_alert(rule_id="HVAC_HIGH_TEMP", asset_id=1, severity="WARNING", summary="s", title="t",
                                 first_ts=T0, last_ts=T0, facts={})
    assert err.value.message == "An alert with the same rule_id, asset_id and first_ts already exists."
    assert db.conns[0].commits == 0
    with pytest.raises(errors.UnknownAsset) as err:
        real(db=ScriptedDb()).create_alert(rule_id="HVAC_HIGH_TEMP", asset_id=404, severity="INFO", summary="s",
                                           title=None, first_ts=T0, last_ts=T0, facts={})
    assert err.value.message == "Unknown asset_id 404."


def test_feed_detects_polls_and_delivers_then_stops(monkeypatch):
    row = alert_row(8)
    monkeypatch.setattr(database_api, "get_latest_alert_cursor", lambda: 7)
    monkeypatch.setattr(database_api, "get_alerts_after", lambda after_id, limit=None: [row] if after_id < 8 else [])
    monkeypatch.setattr(database_api, "get_alert_scope_map",
                        lambda ids: {i: {"building_id": 1, "system_code": "HVAC"} for i in ids})
    box = real()
    detected = []
    monkeypatch.setattr(box, "detect", lambda hours=None: detected.append(hours))
    sink = Sink({"u": lambda b, s: "allow"}, {"s1": "u"})

    async def run():
        box.start_feed(sink)
        box.start_feed(sink)                       # a second start while running does nothing
        for _ in range(150):
            if sink.sent:
                break
            await asyncio.sleep(0.02)
        task = box._task
        box.stop_feed()
        await asyncio.sleep(0)
        return task

    task = asyncio.run(run())
    assert sink.sent == [("s1", 8)] and detected == [None] and box._task is None and task.cancelled()


# ---- wire contract of the edge over the fake box: the status code and detail text of the old handlers ----
def client(alerts=None, ingest=None):
    app = FastAPI()
    app.include_router(alerts_api.create_router(alerts or FakeAlerts()))
    app.include_router(ingestion_api.create_router(ingest or FakeIngest()))   # POST /events moved here (G-84)
    return TestClient(app)


ALERT = {"rule_id": "HVAC_HIGH_TEMP", "asset_id": 1, "severity": "warning", "summary": "s", "first_ts": "2026-12-01T08:00:00Z"}


def test_wire_incident_routes_map_typed_errors_like_the_old_handlers():
    c = client(FakeAlerts(incidents={7: wire_shapes.incident(7)}))
    assert c.get("/incidents/99").json() == {"detail": "Incident not found"}
    assert c.get("/incidents/99").status_code == 404 and c.get("/incidents/99/evidence").status_code == 404
    assert c.get("/incidents", params={"building": "NOPE"}).status_code == 400
    assert c.get("/incidents", params={"building": "NOPE"}).json() == {"detail": "Unknown building_code: NOPE."}
    assert c.get("/incidents").json() == {"incidents": [wire_shapes.incident(7)]}
    assert c.post("/incidents/99/status", json={"status": "resolved"}).status_code == 404
    assert c.post("/incidents/7/status", json={"status": "resolved"}).json() == wire_shapes.incident(7, "resolved")
    again = c.post("/incidents/7/status", json={"status": "open"})
    assert again.status_code == 409 and "cannot move incident 7 from resolved to open" in again.json()["detail"]


def test_wire_manual_alert_status_codes_and_texts():
    c = client()
    ok = c.post("/alerts", json=ALERT)
    assert ok.status_code == 201 and ok.json()["id"] == 1
    dup = c.post("/alerts", json=ALERT)
    assert dup.status_code == 409
    assert dup.json() == {"detail": "An alert with the same rule_id, asset_id and first_ts already exists."}
    unknown_rule = c.post("/alerts", json={**ALERT, "rule_id": "NOPE"})
    assert unknown_rule.status_code == 422 and unknown_rule.json()["detail"].startswith("Unknown rule_id. Allowed: ")
    assert c.post("/alerts", json={**ALERT, "asset_id": 5}).json() == {"detail": "Unknown asset_id 5."}
    assert c.post("/alerts", json={**ALERT, "severity": "loud"}).status_code == 422          # request validators are unchanged
    assert c.post("/alerts", json={**ALERT, "first_ts": "2026-12-01T08:00:00"}).status_code == 422
    assert c.post("/alerts", json={**ALERT, "summary": ""}).status_code == 422


def test_wire_detect_explain_and_database_down_are_503_without_driver_text():
    c = client(FakeAlerts(fail_with=DbUnavailable(f"connection failed password={SECRET}")))
    for method, url, body in (("post", "/alerts/run", None), ("post", "/alerts/1/explain", None), ("get", "/incidents", None),
                              ("get", "/incidents/1", None), ("post", "/alerts", ALERT),
                              ("post", "/incidents/1/status", {"status": "resolved"})):
        r = getattr(c, method)(url, json=body) if body else getattr(c, method)(url)
        assert r.status_code == 503 and r.json() == {"detail": "Database unavailable"} and SECRET not in r.text, url
    assert client().post("/alerts/run", params={"hours": 0}).status_code == 422             # ge=1 bound kept
    assert client().post("/alerts/run").json()["new_alerts"] == 0
    assert client().post("/alerts/9/explain").status_code == 404
    box = FakeAlerts(alerts={9: {}})
    assert client(box).post("/alerts/9/explain").json() == wire_shapes.explain_alert(9)
    assert box.calls == [("explain_alert", (9,), {"use_llm": False})]                       # the route still passes use_llm=False


def test_wire_legacy_events_route_keeps_its_mapping():
    body = {"asset_id": 1, "event_type": "Door_Forced", "ts": "2026-12-01T08:00:00Z"}
    assert client().post("/events", json=body).status_code == 201
    for exc, status, text in ((EventInvalid("Unknown asset_id 1."), 422, "Unknown asset_id 1."),
                              (EventConflict("duplicate"), 409, "duplicate"),
                              (EventUnavailable("x"), 503, "Database unavailable")):
        r = client(ingest=FakeIngest(fail_with=exc)).post("/events", json=body)
        assert (r.status_code, r.json()) == (status, {"detail": text})
    assert client().post("/events", json={**body, "ts": "2099-01-01T00:00:00Z"}).status_code == 422
