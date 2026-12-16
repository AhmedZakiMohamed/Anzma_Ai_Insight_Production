"""Characterisation of the JSON the operational routers return (no database): incidents, alerts, dashboard, freshness / liveness /
data-gaps, analytics execute, chat, the public auth routes, /health and /ready.

Written BEFORE the Pydantic response models of ``app/api/operational_response_models.py`` and kept unchanged after them: the models
only type OpenAPI, so every status code and every byte of every body below must stay as it was.

How the expected bodies are made
* Routes that pass a box result through (incidents, evidence, explain, detect, dashboard, analytics, chat) are compared with
  ``wire(payload)``: ``jsonable_encoder`` + the JSON settings Starlette uses, i.e. exactly what FastAPI did without a response model.
* Routes that reshape rows (alert view, freshness, liveness, data-gaps, login) are compared with a literal written here.
* The payloads come from the real producers where that needs no database: ``alert_validation.explain_alert`` (three outcomes),
  ``canonical.legacy_result_from_envelopes`` (doors rows, device rows, empty / truncated / refused results) and the chat helpers
  ``_reply`` / ``_out_of_scope`` / ``_model_unavailable`` (so the shapes the samples never showed are the shapes the code makes).
"""
import json
import unittest
from datetime import datetime, timedelta, timezone

from fastapi import FastAPI
from fastapi.encoders import jsonable_encoder
from fastapi.testclient import TestClient

from app.api import alerts_api, analytics_api, auth_api, chat_lite, frontend_api, freshness_api
from app.boxes.alerts.errors import AlertNotFound
from app.boxes.alerts.impl import alert_engine
from app.boxes.alerts.impl import alert_validation as val
from app.boxes.analytics.api import AnalyticsAuthorizationError
from app.boxes.analytics.impl.canonical import legacy_result_from_envelopes
from app.boxes.chat.errors import ChatScopeRequired, ChatUnavailable
from app.boxes.chat.impl import answers
from app.boxes.db.api import DbUnavailable
from app.boxes.identity.impl import auth_service
from tests.fakes.alerts import FakeAlerts
from tests.fakes.analytics import FakeAnalytics
from tests.fakes.chat import FakeChat
from tests.fakes.dashboards import FakeDashboards
from tests.fakes.identity import FakeIdentity

UTC = timezone.utc
PLUS2 = timezone(timedelta(hours=2))


def wire(payload) -> str:
    """The body FastAPI wrote for a returned dict before the models: jsonable_encoder, then Starlette's JSON settings."""
    return json.dumps(jsonable_encoder(payload), ensure_ascii=False, allow_nan=False, indent=None, separators=(",", ":"))


class Check(unittest.TestCase):
    def same(self, response, expected, status=200):
        self.assertEqual(response.status_code, status, response.text[:300])
        self.assertEqual(response.text, wire(expected))

    def literal(self, response, expected_json: str, status=200):
        self.assertEqual(response.status_code, status, response.text[:300])
        self.assertEqual(response.text, expected_json)


def client_for(*routers) -> TestClient:
    app = FastAPI()
    for router in routers:
        app.include_router(router)
    return TestClient(app)


# ============================================================================================ incidents
T1 = datetime(2026, 11, 5, 12, 40, 0, 123456, tzinfo=UTC)
T2 = datetime(2026, 11, 5, 15, 30, 0, tzinfo=PLUS2)         # a session time zone other than UTC reaches the response as is
INC_A = {"id": 4, "title": "High temperature - HVAC-CRAC-01 at Server Room (+1 related alert)", "severity": "critical",
         "status": "open", "first_ts": T1, "last_ts": T2, "grouping_rule": "same_asset_or_system_within_15_min",
         "location_id": 3, "zone": "Server Room", "building": "Main Tower", "alert_ids": [11, 12], "rank": 1}
INC_EMPTY = {"id": 5, "title": "Camera offline at Lobby", "severity": "info", "status": "resolved", "first_ts": T1, "last_ts": T1,
             "grouping_rule": "same_asset_or_system_within_15_min", "location_id": 8, "zone": "Lobby", "building": "Annex",
             "alert_ids": [None], "rank": 2}       # array_agg over a LEFT JOIN with no alert
ACTION = {"id": "CHECK_FAN", "priority": 1, "text": "Check the CRAC fan and its supply.", "alert_ids": [11, 12]}
INC_A_DETAIL = {**INC_A, "recommended_actions": [ACTION]}
INC_EMPTY_DETAIL = {**INC_EMPTY, "alert_ids": [], "recommended_actions": []}

EVIDENCE_EVENT = {"source": "event", "record_id": 297, "event_id": 297, "ts": "2026-11-05T12:40:00+00:00",
                  "event_type": "HIGH_TEMPERATURE", "value": 30.36, "unit": "°C", "details": {"setpoint": 20.0, "fan_on": False},
                  "ref": "E1", "verified": True, "problem": None}
EVIDENCE_TELEMETRY = {"source": "telemetry", "record_id": 90, "telemetry_id": 90, "ts": "2026-11-05T12:45:00+00:00",
                      "event_type": "temperature", "value": 31, "unit": "°C", "details": {}, "ref": "E2", "verified": False,
                      "problem": "record 90 no longer exists"}
INCIDENT_EVIDENCE = {
    "incident_id": 4,
    "alerts": [{"alert_id": 11, "rule_id": "HVAC_HIGH_TEMP", "evidence_count": 2, "events": [EVIDENCE_EVENT, EVIDENCE_TELEMETRY],
                "facts": {"peak_value": 34.0, "readings": 11, "fan_off": True}},
               {"alert_id": 12, "rule_id": "MANUAL", "evidence_count": 0, "events": [], "facts": {}}],
    "total": 2, "verified": 1, "unverified": [{"alert_id": 11, "ref": "E2", "problem": "record 90 no longer exists"}]}


class IncidentFake(FakeAlerts):
    def list_incidents(self, *, status=None, severity=None, building_code=None, system_type=None):
        super().list_incidents(building_code=building_code, system_type=system_type)
        return [dict(INC_A), dict(INC_EMPTY)]

    def get_incident(self, incident_id):
        super().get_incident(incident_id)
        return dict(INC_A_DETAIL if incident_id == 4 else INC_EMPTY_DETAIL)

    def set_incident_status(self, incident_id, status):
        super().set_incident_status(incident_id, status)       # the fake's own 404 / 409 rules
        return dict(INC_A_DETAIL, status=status)

    def incident_evidence(self, incident_id):
        super().incident_evidence(incident_id)
        return INCIDENT_EVIDENCE if incident_id == 4 else {"incident_id": incident_id, "alerts": [], "total": 0, "verified": 0,
                                                           "unverified": []}


class IncidentRoutes(Check):
    def client(self):
        return client_for(alerts_api.create_router(IncidentFake(incidents={4: {"status": "open"}, 5: {"status": "resolved"}},
                                                              buildings=("MAIN-TOWER",))))

    def test_list(self):
        c = self.client()
        self.same(c.get("/incidents"), {"incidents": [INC_A, INC_EMPTY]})
        text = c.get("/incidents").text
        self.assertIn('"first_ts":"2026-11-05T12:40:00.123456+00:00"', text)    # +00:00, never Z
        self.assertIn('"last_ts":"2026-11-05T15:30:00+02:00"', text)
        self.assertIn('"alert_ids":[null]', text)
        self.same(c.get("/incidents?building=MAIN-TOWER&system_type=network"), {"incidents": [INC_A, INC_EMPTY]})

    def test_list_refusals(self):
        c = self.client()
        r = c.get("/incidents?building=NOPE")
        self.literal(r, '{"detail":"Unknown building_code: NOPE."}', 400)

    def test_detail(self):
        c = self.client()
        self.same(c.get("/incidents/4"), INC_A_DETAIL)
        self.same(c.get("/incidents/5"), INC_EMPTY_DETAIL)
        self.literal(c.get("/incidents/99"), '{"detail":"Incident not found"}', 404)

    def test_evidence(self):
        c = self.client()
        self.same(c.get("/incidents/4/evidence"), INCIDENT_EVIDENCE)
        self.same(c.get("/incidents/5/evidence"), {"incident_id": 5, "alerts": [], "total": 0, "verified": 0, "unverified": []})
        self.literal(c.get("/incidents/99/evidence"), '{"detail":"Incident not found"}', 404)

    def test_status(self):
        box = IncidentFake(incidents={4: {"status": "open"}})
        c = client_for(alerts_api.create_router(box))
        r = c.post("/incidents/4/status", json={"status": "acknowledged"})
        self.same(r, dict(INC_A_DETAIL, status="acknowledged"))
        self.literal(c.post("/incidents/99/status", json={"status": "resolved"}), '{"detail":"incident 99 not found"}', 404)
        box.incidents[4]["status"] = "resolved"
        self.literal(c.post("/incidents/4/status", json={"status": "open"}),
                     '{"detail":"cannot move incident 4 from resolved to open"}', 409)

    def test_database_down(self):
        c = client_for(alerts_api.create_router(IncidentFake(fail_with=DbUnavailable("x"))))
        for method, path in (("get", "/incidents"), ("get", "/incidents/4"), ("get", "/incidents/4/evidence")):
            self.literal(getattr(c, method)(path), '{"detail":"Database unavailable"}', 503)


# ============================================================================================ alerts
def _stored(i, **kw):
    row = {"id": i, "rule_id": "HVAC_HIGH_TEMP", "detection_method": "rule", "severity": "critical", "status": "open",
           "title": "High temperature - HVAC-CRAC-01", "summary": "Peak 34.0 C.", "first_ts": T1, "last_ts": T2, "detected_ts": T1,
           "incident_id": 4, "asset_id": 1, "asset_name": "HVAC-CRAC-01", "zone": "Server Room", "system": "HVAC"}
    row.update(kw)
    return row


STORED = {1: _stored(1), 2: _stored(2, rule_id="NET_LOSS", detection_method="statistical", severity="warning", status="acknowledged",
                                    title=None, incident_id=None, asset_id=9, asset_name="Core Switch", zone="IDF", system="NETWORKING")}
STORED_EVIDENCE = {"thresholds": {"hvac_temp_warn": 25}, "facts": {"peak_value": 34.0}, "event_count": 1, "events": [EVIDENCE_EVENT],
                   "source": "rule_engine"}

ALERT_1 = ('{"id":1,"rule_id":"HVAC_HIGH_TEMP","detection_method":"RULE","severity":"CRITICAL","status":"OPEN",'
           '"title":"High temperature - HVAC-CRAC-01","summary":"Peak 34.0 C.","first_ts":"2026-11-05T12:40:00.123456Z",'
           '"last_ts":"2026-11-05T15:30:00+02:00","detected_ts":"2026-11-05T12:40:00.123456Z","incident_id":4,"asset_id":1,'
           '"asset_name":"HVAC-CRAC-01","zone":"Server Room","system_type":"HVAC"')
ALERT_2 = ('{"id":2,"rule_id":"NET_LOSS","detection_method":"STATISTICAL","severity":"WARNING","status":"ACKNOWLEDGED",'
           '"title":null,"summary":"Peak 34.0 C.","first_ts":"2026-11-05T12:40:00.123456Z","last_ts":"2026-11-05T15:30:00+02:00",'
           '"detected_ts":"2026-11-05T12:40:00.123456Z","incident_id":null,"asset_id":9,"asset_name":"Core Switch","zone":"IDF",'
           '"system_type":"NETWORK"')

# explain_alert, produced by the real code (no model, no database)
_ASSET = {"id": 1, "name": "HVAC-CRAC-01", "system_type": "HVAC", "location_id": 1, "zone": "Server Room"}
_START = datetime(2026, 11, 5, 12, 0, tzinfo=UTC)


def _high_alert():
    events, n = [], 0
    for i in range(19):
        n += 1
        temp = 20 + 14 * (i / 18) ** 1.2
        etype, sev = ("HIGH_TEMPERATURE", "CRITICAL" if temp > 32 else "WARNING") if temp > 30 else ("TEMPERATURE_READING", "INFO")
        events.append({"id": n, "asset_id": 1, "ts": _START + timedelta(minutes=5 * i), "event_type": etype, "severity": sev,
                       "value": round(temp, 2), "unit": "°C", "details": {"setpoint": 20.0, "fan_on": i < 4}})
    ctx = {"assets": {1: _ASSET}, "ev": {1: events}, "end": _START + timedelta(hours=2)}
    found = [a for fn in alert_engine.RULE_FUNCS for a in fn(ctx)]
    return dict(next(a for a in found if a["rule_id"] == "HVAC_HIGH_TEMP"), id=5, incident_id=2)


def _verification(alert, bad=()):
    events = [dict(e, verified=e["ref"] not in bad, problem="record changed" if e["ref"] in bad else None)
              for e in alert["evidence"]["events"]]
    unverified = [{"alert_id": alert["id"], "ref": e["ref"], "problem": e["problem"]} for e in events if not e["verified"]]
    return {"alert_id": alert["id"], "events": events, "total": len(events), "verified": len(events) - len(unverified),
            "unverified": unverified}


def explain_payloads():
    alert = _high_alert()
    normal = val.explain_alert(alert, _ASSET, use_llm=False, verification=_verification(alert), as_of=_START)
    unverified = val.explain_alert(alert, _ASSET, use_llm=False, verification=_verification(alert, bad=("E1",)), as_of=_START)
    empty = {"id": 7, "rule_id": "HVAC_HIGH_TEMP", "severity": "WARNING", "summary": "x", "asset_id": 1, "incident_id": None,
             "evidence": {"facts": {}, "events": [], "thresholds": {}, "event_count": 0}}
    no_data = val.explain_alert(empty, _ASSET, use_llm=False, verification=None, as_of=None)
    return {5: normal, 6: unverified, 7: no_data}


class AlertFake(FakeAlerts):
    def __init__(self, **kw):
        super().__init__(alerts=kw.pop("alerts", STORED), **kw)
        self.explained = explain_payloads()
        self.detected = {"as_of": "2026-11-05T14:00:00+00:00", "window": {"from": _START - timedelta(days=30), "to": _START + timedelta(hours=2)},
                         "detected": 3, "new_alerts": 2, "incidents_created": 1, "alerts_attached": 1,
                         "limitations": ["Data is current only up to 2026-11-05 14:00 UTC (the latest stored record); later events are not reflected."]}

    def explain_alert(self, alert_id, *, use_llm=True, persist=True):
        self._go("explain_alert", alert_id, use_llm=use_llm)
        if alert_id not in self.explained:
            raise AlertNotFound("Alert not found")
        return self.explained[alert_id]

    def detect(self, hours=None):
        self._go("detect", hours)
        return self.detected


class AlertRoutes(Check):
    def alerts_client(self, **kw):
        return client_for(alerts_api.create_router(AlertFake(**kw)))

    def page_client(self, alerts=STORED, **kw):
        return client_for(frontend_api.create_router(AlertFake(alerts=alerts, **kw), FakeDashboards()))

    def test_list_is_the_alert_view_with_the_page_counters(self):
        c = self.page_client()
        r = c.get("/alerts?limit=2&offset=0")
        self.literal(r, '{"count":2,"limit":2,"offset":0,"items":[' + ALERT_1 + '},' + ALERT_2 + '}]}')
        self.literal(c.get("/alerts?limit=1&offset=1"), '{"count":2,"limit":1,"offset":1,"items":[' + ALERT_2 + '}]}')
        self.literal(self.page_client(alerts={}).get("/alerts"), '{"count":0,"limit":50,"offset":0,"items":[]}')

    def test_list_refusals(self):
        c = self.page_client()
        self.literal(c.get("/alerts?severity=bad"), '{"detail":"severity must be INFO, WARNING or CRITICAL."}', 400)
        self.literal(c.get("/alerts?status=bad"), '{"detail":"status must be OPEN, ACKNOWLEDGED or RESOLVED."}', 400)
        self.assertEqual(c.get("/alerts?limit=0").status_code, 422)

    def test_detail_adds_evidence_and_explanation(self):
        stored_explanation = {"answer": "Peak 34.0 C.", "validation": {"status": "grounding_supported"}}
        alerts = {1: dict(_stored(1), evidence=STORED_EVIDENCE, explanation=stored_explanation, explanation_source="fallback"),
                  2: dict(STORED[2], evidence=None, explanation=None, explanation_source=None)}
        c = self.page_client(alerts=alerts)
        self.literal(c.get("/alerts/1"), ALERT_1 + ',"evidence":' + wire(STORED_EVIDENCE) + ',"explanation":' + wire(stored_explanation)
                     + ',"explanation_source":"fallback"}')
        self.literal(c.get("/alerts/2"), ALERT_2 + ',"evidence":null,"explanation":null,"explanation_source":null}')
        self.literal(c.get("/alerts/99"), '{"detail":"Alert not found"}', 404)

    def test_explain_three_outcomes(self):
        c = self.alerts_client()
        payloads = explain_payloads()
        normal, unverified, no_data = payloads[5], payloads[6], payloads[7]
        self.assertEqual((normal["validation"]["status"], normal["data_sufficiency"]), ("grounding_supported", "complete"))
        self.assertEqual(unverified["validation"]["status"], "failed")
        self.assertEqual((no_data["data_sufficiency"], no_data["evidence"]), ("no_data", []))
        for alert_id, payload in payloads.items():
            self.same(c.post(f"/alerts/{alert_id}/explain"), payload)
        self.same(c.post("/alerts/5/explain?use_llm=true"), normal)
        self.literal(c.post("/alerts/99/explain"), '{"detail":"Alert not found"}', 404)
        self.assertIn('"model_used":null', c.post("/alerts/5/explain").text)
        self.assertIn('"references":{"assets":[1],"incidents":[2]}', c.post("/alerts/5/explain").text)

    def test_run_detection(self):
        c = self.alerts_client()
        r = c.post("/alerts/run?hours=24")
        self.literal(r, '{"as_of":"2026-11-05T14:00:00+00:00","window":{"from":"2026-10-06T12:00:00+00:00",'
                        '"to":"2026-11-05T14:00:00+00:00"},"detected":3,"new_alerts":2,"incidents_created":1,"alerts_attached":1,'
                        '"limitations":["Data is current only up to 2026-11-05 14:00 UTC (the latest stored record); later events are not reflected."]}')
        empty = {"as_of": None, "window": None, "detected": 0, "new_alerts": 0, "incidents_created": 0, "alerts_attached": 0,
                 "limitations": ["The database holds no telemetry or events yet."]}
        box = AlertFake()
        box.detected = empty
        self.same(client_for(alerts_api.create_router(box)).post("/alerts/run"), empty)
        self.assertEqual(c.post("/alerts/run?hours=0").status_code, 422)


# ============================================================================================ dashboard
SUMMARY = {
    "filters": {"system_type": None, "building_id": None, "start_time": "2026-11-04T14:00:00Z", "end_time_exclusive": "2026-11-05T14:00:01Z",
                "data_start": "2026-10-13T00:00:00Z", "data_end_exclusive": "2026-11-05T14:00:01Z"},
    "kpis": {"monitored_assets": {"value": 27, "unit": "assets"},
             "healthy_assets_pct": {"value": 85.19, "unit": "%", "status_counts": {"normal": 23, "warning": 2, "critical": 1, "no_data": 1, "unknown": 0}},
             "alerts_raised": {"value": 14, "unit": "alerts"}, "critical_alerts": {"value": 3, "unit": "alerts"},
             "alert_rate_per_hour": {"value": 0.5833, "unit": "alerts/hour"}, "avg_zone_temp": {"value": None, "unit": "°C"},
             "avg_packet_loss": {"value": 0.12, "unit": "%"},
             "heartbeat_compliance": {"value": 100.0, "unit": "%", "received": 96, "expected": 96}}}
SUMMARY_SCOPED = {**SUMMARY, "filters": {**SUMMARY["filters"], "data_start": None, "data_end_exclusive": None, "start_time": None,
                                         "system_type": "HVAC", "building_id": 2}}
FILTERS = {"systems": [{"code": "ACCESS_CONTROL", "assets": 6}, {"code": "HVAC", "assets": 0}],
           "buildings": [{"building_id": 1, "building_code": "MAIN-TOWER", "name": "Main Tower"}],
           "data_start": "2026-10-13T00:00:00Z", "data_end_exclusive": "2026-11-05T14:00:01Z"}
FILTERS_SCOPED = {"systems": [{"code": "HVAC", "assets": None}], "buildings": FILTERS["buildings"], "data_start": None,
                  "data_end_exclusive": None}
OVERVIEW = {
    "window": {"from": "2026-11-04T14:00:00Z", "to": "2026-11-05T14:00:00Z", "hours": 24, "as_of": "2026-11-05T14:00:00Z",
               "reference": "latest stored record"},
    "systems": [{"type": "HVAC", "status": "WARNING", "assets": 5, "ok": 4, "warning": 1, "critical": 0, "no_data": 0, "unknown": 0},
                {"type": "CCTV", "status": "UNKNOWN", "assets": 0, "ok": 0, "warning": 0, "critical": 0, "no_data": 0, "unknown": 0}],
    "kpis": [{"key": "monitored_assets", "label": "Monitored assets", "value": 27, "unit": "assets", "definition": "Assets in scope.",
              "sub": None},
             {"key": "healthy_assets_pct", "label": "Healthy assets", "value": 85.19, "unit": "%", "definition": "Share of normal assets.",
              "sub": "23 normal, 2 warning, 1 critical, 1 no data, 0 unknown"},
             {"key": "avg_zone_temp", "label": "Average zone temperature", "value": None, "unit": "°C", "definition": "d", "sub": None},
             {"key": "open_incidents", "label": "Open incidents", "value": 2, "unit": "incidents", "sub": "1 critical",
              "definition": "Incidents that are not resolved."}],
    "incident_bars": [{"asset_id": 1, "asset_name": "HVAC-CRAC-01", "system_type": "HVAC", "resolved": 1, "warning": 0, "critical": 1, "info": 0}]}
TRENDS = {"window": {"from": "2026-11-04T14:00:00Z", "to": "2026-11-05T14:00:00Z", "hours": 24}, "bucket_minutes": 60,
          "buckets": ["2026-11-04T14:00:00Z", "2026-11-04T15:00:00Z"],
          "events_by_system": {"HVAC": [3, 0], "NETWORK": [1, 2]}, "hvac_avg_temp": [21.5, None], "bandwidth_avg": [10.12, 11],
          "bandwidth_peak": [55.5, None], "bandwidth_unit": "%", "access_granted": None, "access_denied": [0, 4],
          "top_assets": {"labels": ["HVAC-CRAC-01", "Core Switch"], "values": [12, 7]}}
TRENDS_SCOPED = {**TRENDS, "events_by_system": {"HVAC": [3, 0]}, "bandwidth_avg": [None, None], "bandwidth_peak": [None, None],
                 "access_denied": None, "access_granted": [None, None]}
EQUIPMENT = {"window": {"from": "2026-11-04T14:00:00Z", "to": "2026-11-05T14:00:00Z", "hours": 24},
             "items": [{"asset_id": 1, "name": "HVAC-CRAC-01", "system_type": "HVAC", "building": "Main Tower", "floor": 2,
                        "zone": "Server Room", "status": "CRITICAL", "reason": "Active critical alert", "events": 30, "faults": 4,
                        "warnings": 6, "criticals": 3, "active_criticals": 1, "last_seen": "2026-11-05T14:00:00Z"},
                       {"asset_id": 9, "name": "Core Switch", "system_type": "NETWORK", "building": "Main Tower", "floor": -1,
                        "zone": "IDF", "status": "NO_DATA", "reason": "No readings in the window", "events": 0, "faults": 0,
                        "warnings": 0, "criticals": 0, "active_criticals": 0, "last_seen": None}]}


class DashboardRoutes(Check):
    def client(self, **replies):
        return client_for(frontend_api.create_router(FakeAlerts(), FakeDashboards(**replies)))

    def test_filters(self):
        self.same(self.client(filters=FILTERS).get("/dashboard/filters"), FILTERS)
        self.same(self.client(filters=FILTERS_SCOPED).get("/dashboard/filters"), FILTERS_SCOPED)
        self.assertIn('"assets":null', self.client(filters=FILTERS_SCOPED).get("/dashboard/filters").text)

    def test_summary(self):
        self.same(self.client(summary=SUMMARY).get("/dashboard/summary"), SUMMARY)
        self.same(self.client(summary=SUMMARY_SCOPED).get("/dashboard/summary?system_type=HVAC&building_id=2"), SUMMARY_SCOPED)

    def test_overview(self):
        self.same(self.client(overview=OVERVIEW).get("/dashboard/overview?hours=24"), OVERVIEW)
        self.assertIn('"sub":null', self.client(overview=OVERVIEW).get("/dashboard/overview").text)

    def test_trends(self):
        self.same(self.client(trends=TRENDS).get("/dashboard/trends"), TRENDS)
        self.same(self.client(trends=TRENDS_SCOPED).get("/dashboard/trends?system_type=HVAC"), TRENDS_SCOPED)

    def test_equipment_health(self):
        self.same(self.client(equipment=EQUIPMENT).get("/dashboard/equipment-health"), EQUIPMENT)

    def test_refusals(self):
        c = self.client()
        self.literal(c.get("/dashboard/overview?hours=0"), '{"detail":"hours must be between 1 and 168."}', 400)
        self.literal(c.get("/dashboard/trends?system_type=NOPE"), '{"detail":"Unknown system_type. Allowed: HVAC, NETWORK, ACCESS, CCTV, FIRE_ALARM."}', 400)


# ============================================================================================ freshness, liveness, data gaps
NOW = datetime(2026, 11, 5, 14, 0, 0, tzinfo=UTC)
EVALUATED = datetime(2026, 11, 5, 13, 59, 30, 500000, tzinfo=UTC)
GAP_START = datetime(2026, 11, 5, 9, 45, tzinfo=PLUS2)


def _fresh(**kw):
    row = {"building_code": "MAIN-TOWER", "source_code": "BMS-1", "asset_code": "CCTV-CAM-02", "record_kind": "event",
           "metric_code": None, "event_type": "heartbeat", "freshness": "MISSING", "last_observed_at": GAP_START,
           "last_received_at": None, "age_seconds": 351938, "expected_interval_seconds": 3600, "evaluated_at": EVALUATED,
           "open_gap_start": GAP_START, "open_gap_detected_at": EVALUATED, "open_gap_expected_interval": 3600,
           "open_gap_opened_in_work_hours": False, "open_gap_cause": "UNKNOWN"}
    row.update(kw)
    return row


def _live(**kw):
    row = {"building_code": "MAIN-TOWER", "source_code": "BMS-1", "state": "SILENT", "reason_code": "NO_RECENT_DATA",
           "reason_message": "Nothing received for 3 intervals.", "evaluated_at": EVALUATED, "last_received_at": GAP_START,
           "age_seconds": 900, "expected_interval_seconds": 300, "active_series_count": 12, "stale_series_count": 12,
           "missing_series_count": 0, "mass_stale": True, "last_success_at": GAP_START, "last_error_at": EVALUATED,
           "last_error": "timeout", "connector_status": {"version": "1.2", "polling": {"ok": False, "retries": 3}, "tags": ["a", None]}}
    row.update(kw)
    return row


def _gap(**kw):
    row = {"gap_id": 1, "building_code": "MAIN-TOWER", "source_code": None, "asset_code": "NET-SW-02", "record_kind": "telemetry",
           "metric_code": "cpu_load", "event_type": None, "gap_start": GAP_START, "gap_end": None, "detected_at": EVALUATED,
           "expected_interval_seconds": 900, "opened_in_work_hours": False, "cause": "UNKNOWN", "cause_updated_at": EVALUATED,
           "closed_by": None, "closed_at": None, "last_evaluated_at": EVALUATED}
    row.update(kw)
    return row


class FreshnessRoutes(Check):
    def client(self, **reads):
        return client_for(freshness_api.create_router(FakeAlerts(**reads), clock=lambda: NOW))

    def test_freshness(self):
        snapshot = {"series_at": EVALUATED, "source_at": None}
        rows = [_fresh(), _fresh(asset_code="NET-SW-02", record_kind="telemetry", metric_code="cpu_load", event_type=None,
                                 freshness="FRESH", last_observed_at=EVALUATED, last_received_at=EVALUATED, age_seconds=0,
                                 open_gap_start=None, open_gap_detected_at=None, open_gap_expected_interval=None,
                                 open_gap_opened_in_work_hours=None, open_gap_cause=None, source_code=None, building_code=None)]
        c = self.client(freshness_page=lambda *a, **k: (snapshot, 27, [{"freshness": "MISSING", "count": 26}, {"freshness": "FRESH", "count": 1}], rows))
        r = c.get("/api/v1/freshness?limit=2")
        body = r.json()
        self.assertEqual(r.status_code, 200)
        self.assertEqual(list(body), ["evaluated_at", "evaluation_age_seconds", "snapshot_stale", "state_counts", "limit", "offset",
                                      "total", "next_offset", "items"])
        self.assertEqual((body["evaluated_at"], body["evaluation_age_seconds"], body["next_offset"]), ("2026-11-05T13:59:30.500000Z", 29, 2))
        self.assertEqual(body["state_counts"], {"FRESH": 1, "MISSING": 26, "STALE": 0, "UNKNOWN": 0})
        self.assertEqual(list(body["state_counts"]), ["FRESH", "MISSING", "STALE", "UNKNOWN"])
        self.assertEqual(body["items"][0], {
            "building_code": "MAIN-TOWER", "source_code": "BMS-1", "asset_code": "CCTV-CAM-02", "record_kind": "event", "metric_code": None,
            "event_type": "heartbeat", "freshness": "MISSING", "last_observed_at": "2026-11-05T07:45:00Z", "last_received_at": None,
            "age_seconds": 351938, "expected_interval_seconds": 3600, "evaluated_at": "2026-11-05T13:59:30.500000Z",
            "open_gap": {"gap_start": "2026-11-05T07:45:00Z", "detected_at": "2026-11-05T13:59:30.500000Z",
                         "expected_interval_seconds": 3600, "opened_in_work_hours": False, "cause": "UNKNOWN"}})
        self.assertIsNone(body["items"][1]["open_gap"])
        self.assertEqual(list(body["items"][1]), list(body["items"][0]))
        self.assertEqual(r.text, json.dumps(body, ensure_ascii=False, separators=(",", ":")))

    def test_freshness_with_no_snapshot_and_no_rows(self):
        c = self.client(freshness_page=lambda *a, **k: ({"series_at": None, "source_at": None}, 0, [], []))
        self.literal(c.get("/api/v1/freshness"),
                     '{"evaluated_at":null,"evaluation_age_seconds":null,"snapshot_stale":true,'
                     '"state_counts":{"FRESH":0,"MISSING":0,"STALE":0,"UNKNOWN":0},"limit":100,"offset":0,"total":0,'
                     '"next_offset":null,"items":[]}')

    def test_freshness_refusals(self):
        c = self.client(freshness_page=lambda *a, **k: None)
        self.literal(c.get("/api/v1/freshness?limit=0"), '{"detail":"limit must be between 1 and 500."}', 400)
        self.literal(c.get("/api/v1/freshness?state=nope"), '{"detail":"Invalid state filter."}', 400)
        self.literal(c.get("/api/v1/freshness?building=NOPE"), '{"detail":"Unknown building_code: NOPE."}', 400)

    def test_liveness_items(self):
        long_error = "x" * 600
        rows = [_live(), _live(source_code="SIM-1", state="UNKNOWN", reason_code=None, reason_message=None, last_received_at=None,
                              age_seconds=None, expected_interval_seconds=None, mass_stale=False, last_success_at=None,
                              last_error_at=None, last_error=None, connector_status=None),
                _live(source_code="REST-1", last_error=long_error, connector_status={"blob": "y" * 9000})]
        c = self.client(source_liveness_page=lambda *a, **k: ({"series_at": None, "source_at": EVALUATED}, 3, rows))
        r = c.get("/api/v1/sources/liveness?limit=5")
        body = r.json()
        self.assertEqual(r.status_code, 200)
        self.assertEqual(list(body), ["evaluated_at", "evaluation_age_seconds", "snapshot_stale", "limit", "offset", "total",
                                      "next_offset", "items"])
        first, unknown, big = body["items"]
        self.assertEqual(first, {
            "building_code": "MAIN-TOWER", "source_code": "BMS-1", "state": "SILENT", "reason_code": "NO_RECENT_DATA",
            "reason_message": "Nothing received for 3 intervals.", "evaluated_at": "2026-11-05T13:59:30.500000Z",
            "last_received_at": "2026-11-05T07:45:00Z", "age_seconds": 900, "expected_interval_seconds": 300,
            "active_series_count": 12, "stale_series_count": 12, "missing_series_count": 0, "mass_stale": True,
            "last_success_at": "2026-11-05T07:45:00Z", "last_error_at": "2026-11-05T13:59:30.500000Z", "last_error": "timeout",
            "last_error_truncated": False,
            "connector_status": {"version": "1.2", "polling": {"ok": False, "retries": 3}, "tags": ["a", None]},
            "connector_status_omitted": False})
        self.assertEqual(list(first), list(unknown))
        self.assertEqual((unknown["connector_status"], unknown["connector_status_omitted"], unknown["reason_code"], unknown["last_error"]),
                         (None, False, None, None))
        self.assertEqual((len(big["last_error"]), big["last_error_truncated"], big["connector_status"], big["connector_status_omitted"]),
                         (500, True, None, True))
        self.assertEqual(r.text, json.dumps(body, ensure_ascii=False, separators=(",", ":")))

    def test_liveness_empty(self):
        c = self.client(source_liveness_page=lambda *a, **k: ({"series_at": EVALUATED, "source_at": None}, 0, []))
        self.literal(c.get("/api/v1/sources/liveness?limit=5"),
                     '{"evaluated_at":"2026-11-05T13:59:30.500000Z","evaluation_age_seconds":29,"snapshot_stale":false,'
                     '"limit":5,"offset":0,"total":0,"next_offset":null,"items":[]}')

    def test_data_gaps(self):
        history = [{"gap_id": 1, "old_cause": None, "new_cause": "UNKNOWN", "changed_at": EVALUATED},
                   {"gap_id": 1, "old_cause": "UNKNOWN", "new_cause": "SOURCE_SUSPECTED", "changed_at": NOW}]
        rows = [_gap(), _gap(gap_id=2, source_code="BMS-1", gap_end=NOW, closed_by="telemetry", closed_at=NOW, cause="NO_DATA",
                             opened_in_work_hours=None, expected_interval_seconds=None, cause_updated_at=None, last_evaluated_at=None)]
        c = self.client(data_gap_page=lambda *a, **k: (rows, 2, history))
        r = c.get("/api/v1/data-gaps?status=ALL&limit=5")
        body = r.json()
        self.assertEqual(r.status_code, 200)
        self.assertEqual(list(body), ["status", "limit", "offset", "total", "next_offset", "items"])
        self.assertEqual(body["status"], "all")
        first, second = body["items"]
        self.assertEqual(first["cause_history"], [{"old_cause": None, "new_cause": "UNKNOWN", "changed_at": "2026-11-05T13:59:30.500000Z"},
                                                  {"old_cause": "UNKNOWN", "new_cause": "SOURCE_SUSPECTED", "changed_at": "2026-11-05T14:00:00Z"}])
        self.assertEqual(second["cause_history"], [])
        self.assertEqual((first["gap_end"], first["closed_by"], second["gap_end"], second["closed_by"]), (None, None, "2026-11-05T14:00:00Z", "telemetry"))
        self.assertEqual(list(first), ["building_code", "source_code", "asset_code", "record_kind", "metric_code", "event_type", "gap_start",
                                       "gap_end", "detected_at", "expected_interval_seconds", "opened_in_work_hours", "cause",
                                       "cause_updated_at", "closed_by", "closed_at", "last_evaluated_at", "cause_history"])
        self.assertEqual(r.text, json.dumps(body, ensure_ascii=False, separators=(",", ":")))

    def test_data_gaps_refusals(self):
        c = self.client(data_gap_page=lambda *a, **k: ([], 0, []))
        self.literal(c.get("/api/v1/data-gaps?status=bad"), '{"detail":"status must be open, closed, or all."}', 400)
        self.literal(c.get("/api/v1/data-gaps?since=yesterday"), '{"detail":"since must be an RFC 3339 timestamp with a timezone."}', 400)
        self.literal(c.get("/api/v1/data-gaps"), '{"status":"open","limit":100,"offset":0,"total":0,"next_offset":null,"items":[]}')


# ============================================================================================ analytics execute
def _envelope(tool, rows, *, columns, status="PARTIAL", limitations=(), data_as_of="2026-11-05T14:00:00Z", truncated=False):
    return {"result_id": "res_" + "a" * 32, "tool": tool, "parameters": {}, "data_as_of": data_as_of, "generated_at": "2026-12-13T09:23:03.938964Z",
            "source_ids": ["BMS-1"], "complete": status == "COMPLETE" and not truncated, "quality": "GOOD", "truncated": truncated,
            "columns": columns, "rows": rows, "total_rows": len(rows), "limitations": list(limitations), "query_version": "1",
            "trace_id": "b" * 32, "status": status}


class _Cursor:
    """Answers the one query ``canonical._event_metadata`` makes."""

    def __init__(self, rows):
        self.rows = rows

    def execute(self, sql, params=None):
        pass

    def fetchall(self):
        return self.rows


_META = [{"event_id": "943", "source_event_id": "ext-943", "ts": datetime(2026, 11, 15, 0, 45, tzinfo=UTC), "source_code": "ACS-1",
          "asset_code": "DOOR-01", "asset_name": "Main Door", "location_name": "Lobby", "building_code": "MAIN-TOWER",
          "building_name": "Main Tower", "timezone": "Etc/GMT-2", "local_ts": datetime(2026, 11, 15, 2, 45)},
         {"event_id": "944", "source_event_id": None, "ts": datetime(2026, 11, 15, 1, 5, tzinfo=UTC), "source_code": None,
          "asset_code": "DOOR-01", "asset_name": "Main Door", "location_name": "Lobby", "building_code": "MAIN-TOWER",
          "building_name": "Main Tower", "timezone": "Etc/GMT-2", "local_ts": datetime(2026, 11, 15, 3, 5)}]
_LIMIT_DATA_AS_OF = {"code": "DATA_AS_OF_UNKNOWN", "message": "The source reported no data_as_of.", "details": {"sources": ["ACS-1"]}}
_LIMIT_COMPLETION = {"code": "COMPLETION_NOT_CONFIRMED", "message": "Ingestion completeness for this period is not confirmed.",
                     "details": {"reason": "no door sources are mapped for this building", "sources": []}}
_REF = {"kind": "event_record", "id": "943", "observed_at": "2026-11-15T00:45:00Z", "event_type": "door_opened"}


def doors_result(rows=True, **kw):
    tool_rows = ([{"building_code": "MAIN-TOWER", "source_code": "ACS-1", "door_external_id": "d-1", "asset_code": "DOOR-01",
                   "asset_name": "Main Door", "opening_count": 2, "uncounted_door_forced_events": 0,
                   "evidence_refs": [_REF, dict(_REF, id="944", observed_at="2026-11-15T01:05:00Z")]}] if rows else [])
    env = _envelope("doors.after_hours", tool_rows, limitations=[_LIMIT_DATA_AS_OF, _LIMIT_COMPLETION],
                    columns=["building_code", "source_code", "door_external_id", "asset_code", "asset_name", "opening_count",
                             "uncounted_door_forced_events"], **kw)
    params = {"start_date": "2026-10-13", "end_date": "2026-12-13", "building_code": None, "after_local": "20:00"}
    return legacy_result_from_envelopes("doors.after_hours", [env], params, _Cursor(_META))


def offline_result(**kw):
    session = {"cutoff_reason": None, "cutoff_utc": None, "duration_is_lower_bound": False, "duration_seconds": 3600,
               "end_utc": "2026-11-15T01:45:00Z", "evidence_refs": [dict(_REF, event_type="camera_offline")], "ongoing_at_period_start": False,
               "open": False, "overlap_end_utc": "2026-11-15T01:45:00Z", "overlap_seconds": 3600, "overlap_start_utc": "2026-11-15T00:45:00Z",
               "recovery_observed": True, "repeated_start_events": 0, "start_utc": "2026-11-15T00:45:00Z", "started_in_period": True}
    values = {"building_code": "MAIN-TOWER", "source_code": None, "asset_external_id": None, "asset_code": "CCTV-CAM-02",
              "asset_name": "Control Room Camera", "system_type": "CCTV", "initial_state": "UNKNOWN", "outages_started_in_period": 2,
              "outages_ongoing_at_period_start": 0, "downtime_seconds_in_period": 2309884.031505, "open_at_period_end": True,
              "state_at_period_end": "UNKNOWN", "duration_is_lower_bound": True, "flapping": "not_evaluated",
              "orphan_offline_end_count": 0, "orphan_offline_end_refs": [], "duplicate_events_ignored": 0,
              "initial_state_evidence_refs": [], "sessions": [session], "ongoing_at_start": False,
              "evidence_refs": [dict(_REF, event_type="camera_offline")]}
    quiet = dict(values, asset_code="NET-SW-01", asset_name="Core Switch", system_type="NETWORKING", outages_started_in_period=0,
                 sessions=[], evidence_refs=[])
    env = _envelope("devices.offline_frequency", [values, quiet], columns=list(values), limitations=[_LIMIT_COMPLETION], **kw)
    params = {"start_date": "2026-10-13", "end_date": "2026-12-13", "building_code": None, "systems": ["CCTV", "NETWORKING"]}
    return legacy_result_from_envelopes("devices.offline_frequency", [env], params, _Cursor([]))


class AnalyticsRoutes(Check):
    BODY_DOORS = {"analysis": "doors.after_hours", "start_date": "2026-10-13", "end_date": "2026-12-13"}
    BODY_OFFLINE = {"analysis": "devices.offline_frequency", "start_date": "2026-10-13", "end_date": "2026-12-13", "building_code": "MAIN-TOWER"}

    def post(self, result, body, **kw):
        return client_for(analytics_api.create_router(FakeAnalytics(result=result, **kw))).post("/api/v1/analytics/execute", json=body)

    def test_doors_with_rows(self):
        result = doors_result()
        self.assertEqual(len(result["rows"]), 2)
        self.assertEqual(sorted(result["rows"][0]), sorted(["building_code", "building", "asset_code", "door", "location", "observed_at_utc",
                                                           "observed_at_local", "timezone", "evidence_refs", "canonical_values"]))
        r = self.post(result, self.BODY_DOORS)
        self.same(r, result)
        self.assertEqual(result["status"], "PARTIAL")
        self.assertIsNone(result["complete"])
        self.assertIn('"observed_at_utc":"2026-11-15T00:45:00Z"', r.text)
        self.assertIn('"observed_at_local":"2026-11-15T02:45:00"', r.text)            # local time carries no offset
        self.assertIn('"evidence_refs":[{"event_id":943,"source_event_id":"ext-943","source_code":"ACS-1","kind":"event_record"', r.text)

    def test_doors_empty(self):
        result = doors_result(rows=False)
        self.assertEqual((result["rows"], result["total_rows"]), ([], 0))
        self.same(self.post(result, self.BODY_DOORS), result)

    def test_offline_with_rows_and_systems(self):
        result = offline_result()
        self.assertEqual([row["asset_code"] for row in result["rows"]], ["CCTV-CAM-02"])    # only assets with a new outage
        self.assertEqual(result["parameters"]["systems"], ["CCTV", "NETWORKING"])
        r = self.post(result, self.BODY_OFFLINE)
        self.same(r, result)
        self.assertIn('"downtime_seconds_in_period":2309884.031505', r.text)

    def test_complete_truncated_and_refused_statuses(self):
        complete = doors_result()
        complete.update({"status": "COMPLETE", "complete": True, "canonical_complete": True, "completeness": "COMPLETE"})
        self.same(self.post(complete, self.BODY_DOORS), complete)
        for status in ("UNSUPPORTED", "CANNOT_COMPUTE"):
            refused = offline_result(status=status)
            self.assertEqual(refused["status"], status)
            self.same(self.post(refused, self.BODY_OFFLINE), refused)
        truncated = offline_result(truncated=True)
        self.assertTrue(truncated["truncated"])
        self.same(self.post(truncated, self.BODY_OFFLINE), truncated)

    def test_refusals(self):
        body = {**self.BODY_DOORS, "end_date": "2026-10-01"}
        self.literal(self.post(None, body), '{"detail":"end_date must be on or after start_date"}', 422)
        self.literal(self.post(None, {**self.BODY_DOORS, "after_local": "20:00:00+02:00"}),
                     '{"detail":"after_local must be a timezone-free local clock time"}', 422)
        denied = AnalyticsAuthorizationError("ANALYSIS_SCOPE_DENIED", "Your role does not allow this analysis for the selected building.")
        self.literal(self.post(None, self.BODY_DOORS, fail_with=denied),
                     '{"detail":{"code":"ANALYSIS_SCOPE_DENIED","message":"Your role does not allow this analysis for the selected building."}}', 403)


# ============================================================================================ chat
def _incident_reply():
    return answers._reply("Open incidents: 1.\n- Incident 4 (critical)", "en", "FALLBACK", True,
                          [{"ref": "F1", "text": "Incident 4 — open from 2026-11-05 to 2026-11-05; linked alerts: 11, 12"}],
                          extra={"count": 1, "session_state": {"last_incident_id": 4}})


def chat_replies():
    analytics = doors_result()
    analytics["rows"] = analytics["rows"][:1]
    analytics_reply = answers._reply(
        "In the Core records currently available, I found 2 explicit door-open events at or after 20:00 local time.", "en",
        "DETERMINISTIC_ANALYTICS", True, [{"ref": "E1", "text": "Core event_id=943; source_event_id=ext-943; source=ACS-1"}], sufficient=False,
        extra={"result": analytics, "limitations": analytics["limitations"], "data_as_of": analytics["data_as_of"],
               "tool_routing": "DETERMINISTIC_FALLBACK"})
    return {
        "scalar": answers._reply("Temperature of CRAC Unit 1: 24.5 C", "en", "DATABASE", True,
                                 [{"ref": "Q1", "text": "Temperature readings for CRAC Unit 1 — latest 24.50 at 2026-11-05 13:55:00+00:00"}],
                                 extra={"count": 1, "metric": "temperature", "value": 24.5, "ts": "2026-11-05 13:55:00+00:00",
                                        "asset_name": "CRAC Unit 1"}),
        "alerts": answers._reply("There are 3 open alerts.", "en", "DATABASE", True, [{"ref": "Q1", "text": "Alerts — 3 open"}], hours=24,
                                 extra={"count": 3, "severity": None, "open_only": True, "session_state": {"last_assets": []}}),
        "incidents": _incident_reply(),
        "out_of_scope_en": answers._out_of_scope("en"),
        "out_of_scope_ar": answers._out_of_scope("ar"),
        "analytics": analytics_reply,
        "model_down": answers._model_unavailable(analytics_reply, "en"),
        "refused": answers._reply("I cannot compute this analysis: no source.", "en", "DETERMINISTIC_ANALYTICS", False, [], sufficient=False,
                                  extra={"result": offline_result(status="CANNOT_COMPUTE"), "limitations": ["no source"], "data_as_of": None,
                                         "tool_routing": "MODEL_TOOL"}),
        "hvac": answers._reply("CRAC Unit 1 is above 25C.", "en", "FALLBACK", True, [{"ref": "F1", "text": "t"}], hours=6,
                               extra={"count": 1, "asset_name": "CRAC Unit 1", "threshold": 25.0, "session_state": {"last_alert_id": 3},
                                      "alert_id": 3}),
    }


class ChatRoutes(Check):
    def post(self, reply, body=None, **kw):
        return client_for(chat_lite.create_router(FakeChat(reply, **kw))).post("/chat", json=body or {"message": "How many open alerts?"})

    def test_questions(self):
        r = client_for(chat_lite.create_router(FakeChat())).get("/chat/questions")
        self.same(r, {"questions": ["Which doors opened after hours from 2026-11-01 to 2026-11-07?"], "extra": [],
                      "intents": ["grounded_db_questions"]})

    def test_every_answer_shape(self):
        for name, reply in chat_replies().items():
            with self.subTest(name):
                self.same(self.post(reply), reply)

    def test_answer_with_sources_and_session_state(self):
        reply = chat_replies()["incidents"]
        r = self.post(reply, {"message": "Are there open incidents?", "history": [{"role": "user", "content": "hi"}],
                              "session_state": {"last_assets": ["CRAC Unit 1"]}})
        self.same(r, reply)
        self.assertIn('"sources":[{"ref":"F1"', r.text)
        self.assertIn('"session_state":{"last_incident_id":4}', r.text)
        self.assertIn('"window":null', r.text)

    def test_arabic_is_not_escaped(self):
        r = self.post(chat_replies()["out_of_scope_ar"])
        self.assertIn("هذا خارج ما يمكنني", r.text)
        self.assertNotIn("\\u06", r.text)

    def test_refusals(self):
        scalar = chat_replies()["scalar"]
        self.assertEqual(self.post(scalar, {"message": "x"}).status_code, 422)             # shorter than the 2 characters ChatIn needs
        self.literal(self.post(scalar, {"message": "  "}), '{"detail":"message is required"}', 400)
        scope = ChatScopeRequired("Select a building.")
        self.literal(self.post(scalar, fail_with=scope), '{"detail":{"code":"AUTH_SCOPE_REQUIRED","message":"Select a building."}}', 403)
        self.literal(self.post(scalar, fail_with=ChatUnavailable("Chat data is temporarily unavailable")),
                     '{"detail":"Chat data is temporarily unavailable"}', 503)


# ============================================================================================ public auth routes
class AuthRoutes(Check):
    def client(self, identity=None):
        return client_for(auth_api.create_router(identity or FakeIdentity()))

    def test_login(self):
        expires = datetime(2026, 12, 13, 18, 0, 0, tzinfo=UTC)
        outcome = auth_service.LoginOutcome(True, "OK", None, "T" * 43, auth_service.Principal("user", 7, "u@example.test", "U", 5), expires)
        r = self.client(FakeIdentity(results={"login": outcome})).post("/auth/login", json={"email": "u@example.test", "password": "pw"})
        self.literal(r, '{"status":"authenticated","user":{"user_id":7,"email":"u@example.test","display_name":"U"},'
                        '"expires_at":"2026-12-13T18:00:00+00:00"}')
        self.assertIn("anzma_session=", r.headers["set-cookie"])

    def test_login_with_a_blank_display_name(self):
        outcome = auth_service.LoginOutcome(True, "OK", None, "T" * 43, auth_service.Principal("user", 7, "u@example.test", None, 5),
                                            datetime(2026, 12, 13, 18, 0, 0, tzinfo=UTC))
        r = self.client(FakeIdentity(results={"login": outcome})).post("/auth/login", json={})
        self.assertIn('"display_name":null', r.text)

    def test_login_refusals(self):
        c = self.client(FakeIdentity(results={"login_retry_after": 30}))
        r = c.post("/auth/login", json={"email": "a", "password": "b"})
        self.literal(r, '{"detail":{"code":"AUTH_RATE_LIMITED","message":"Too many sign-in attempts. Try again shortly."}}', 429)
        self.assertEqual(r.headers["retry-after"], "30")

    def test_session_and_logout(self):
        principal = auth_service.Principal("user", 7, "u@example.test", "U", 5)
        c = self.client(FakeIdentity(principals={"tok": principal}))
        self.literal(c.post("/auth/session", headers={"Authorization": "Bearer tok"}), '{"status":"authenticated"}')
        self.literal(c.post("/auth/session"), '{"detail":{"code":"AUTH_MISSING","message":"Bearer credentials are required."}}', 401)
        self.literal(c.post("/auth/session", headers={"Authorization": "Bearer nope"}),
                     '{"detail":{"code":"AUTH_INVALID","message":"Bearer credentials are invalid."}}', 401)
        self.literal(c.post("/auth/logout"), '{"status":"logged_out"}')

    def test_forgot_password_is_a_202_with_the_fixed_message(self):
        r = self.client().post("/auth/forgot-password", json={"email": "nobody@example.test"})
        self.literal(r, '{"status":"accepted","message":"If an eligible account exists, the password-reset request has been accepted."}', 202)
        self.literal(self.client().post("/auth/forgot-password", content=b"not json"),
                     '{"detail":{"code":"AUTH_REQUEST_INVALID","message":"The account request is invalid."}}', 400)

    def test_accept_invite_and_reset_password(self):
        c = self.client()
        self.literal(c.post("/auth/accept-invite", json={"token": "t", "password": "p"}), '{"status":"completed"}')
        self.literal(c.post("/auth/reset-password", json={"token": "t", "password": "p"}), '{"status":"completed"}')
        self.literal(c.post("/auth/reset-password", content=b"[]"),
                     '{"detail":{"code":"AUTH_REQUEST_INVALID","message":"The account request is invalid."}}', 400)


# ============================================================================================ health and ready
class HealthRoutes(Check):
    def test_bodies(self):
        from app import main
        from app.boxes.db import api as database_api
        client = TestClient(main.api)
        self.literal(client.get("/health"), '{"status":"ok"}')
        original = database_api.check_ready
        try:
            database_api.check_ready = lambda: None
            self.literal(client.get("/ready"), '{"status":"ready","database":"up"}')

            def down():
                raise DbUnavailable("db down")
            database_api.check_ready = down
            self.literal(client.get("/ready"), '{"status":"not_ready","database":"down"}', 503)
        finally:
            database_api.check_ready = original


if __name__ == "__main__":
    unittest.main()
