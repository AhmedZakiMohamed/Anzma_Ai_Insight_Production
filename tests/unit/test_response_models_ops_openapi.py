"""OpenAPI types the responses of the operational routers (``app/api/operational_response_models.py``) and nothing else moved.

The byte-for-byte behaviour is pinned by ``test_response_models_ops_characterisation.py``; this file pins the documents: which route
answers with which schema, which routes are still untyped (and why), that the request side is the one it was, and that the redacted
real samples under ``frontend/contract/samples/real`` (read only) fit the models and come back unchanged.
"""
import json
import unittest
from pathlib import Path

from app import main
from app.api import operational_response_models as models

SPEC = main.api.openapi()
SAMPLES = Path(__file__).resolve().parents[2] / "frontend" / "contract" / "samples" / "real"

# (method, path) -> (success status, response component)
TYPED = {
    ("get", "/incidents"): ("200", "IncidentListResponse"),
    ("get", "/incidents/{incident_id}"): ("200", "IncidentDetailResponse"),
    ("get", "/incidents/{incident_id}/evidence"): ("200", "IncidentEvidenceResponse"),
    ("post", "/incidents/{incident_id}/status"): ("200", "IncidentDetailResponse"),
    ("get", "/alerts"): ("200", "AlertListResponse"),
    ("get", "/alerts/{alert_id}"): ("200", "AlertDetailResponse"),
    ("post", "/alerts/{alert_id}/explain"): ("200", "AlertExplainResponse"),
    ("post", "/alerts/run"): ("200", "AlertDetectResponse"),
    ("get", "/dashboard/filters"): ("200", "DashboardViewFiltersResponse"),
    ("get", "/dashboard/summary"): ("200", "DashboardViewSummaryResponse"),
    ("get", "/dashboard/overview"): ("200", "DashboardViewOverviewResponse"),
    ("get", "/dashboard/trends"): ("200", "DashboardViewTrendsResponse"),
    ("get", "/dashboard/equipment-health"): ("200", "DashboardViewEquipmentHealthResponse"),
    ("get", "/api/v1/freshness"): ("200", "FreshnessResponse"),
    ("get", "/api/v1/sources/liveness"): ("200", "LivenessResponse"),
    ("get", "/api/v1/data-gaps"): ("200", "DataGapsResponse"),
    ("get", "/chat/questions"): ("200", "ChatQuestionsResponse"),
    ("post", "/chat"): ("200", "ChatAnswerResponse"),
    ("post", "/api/v1/analytics/execute"): ("200", "AnalyticsExecuteResponse"),
    ("post", "/auth/login"): ("200", "AuthLoginResponse"),
    ("post", "/auth/session"): ("200", "AuthStatusResponse"),
    ("post", "/auth/logout"): ("200", "AuthStatusResponse"),
    ("post", "/auth/change-password"): ("200", "AuthStatusResponse"),
    ("post", "/auth/forgot-password"): ("202", "AuthForgotPasswordResponse"),
    ("post", "/auth/reset-password"): ("200", "AuthStatusResponse"),
    ("post", "/auth/accept-invite"): ("200", "AuthStatusResponse"),
    ("get", "/health"): ("200", "HealthResponse"),
    ("get", "/ready"): ("200", "ReadyResponse"),
}
# Out of this batch on purpose: POST /alerts and POST /events (legacy manual writes), /api/v1/ingest/* (the ingestion contract has its own
# envelope), the alert stream routes (a replay cursor / Socket.IO feed), connectors test-connection and the role-default layout save.
STILL_UNTYPED = {("post", "/alerts"), ("post", "/events"), ("post", "/api/v1/ingest/batches"), ("get", "/api/v1/ingest/batches/{batch_id}"),
                 ("post", "/api/v1/ingest/inventory-snapshots"), ("get", "/api/v1/ingest/inventory-snapshots/state"),
                 ("get", "/api/v1/alerts/stream"), ("get", "/api/v1/alerts/stream/latest"), ("post", "/api/v1/connectors/test-connection"),
                 ("put", "/api/v1/dashboard/layout/default/{role_id}"),
                 ("post", "/api/v1/ingest/manifests"), ("get", "/api/v1/connectors"), ("get", "/api/v1/connectors/manifests"),
                 ("get", "/api/v1/connectors/{source}/status"), ("get", "/api/v1/connectors/{source}/mapping-review"),
                 ("get", "/api/v1/discovery/{source}/tree"), ("get", "/api/v1/discovery/{source}/gaps"),
                 ("post", "/api/v1/discovery/{source}/discover-now"),
                 ("get", "/api/v1/estate"), ("get", "/api/v1/estate/{source}/nodes"),
                 ("get", "/api/v1/estate/tree"), ("post", "/api/v1/discovery/{source}/placements"), ("post", "/api/v1/discovery/{source}/safety-confirmations"),
                 ("get", "/teams"), ("post", "/teams"), ("get", "/teams/people"), ("get", "/teams/roles"), ("get", "/teams/options"), ("get", "/teams/coverage"), ("patch", "/teams/{team_id}"), ("delete", "/teams/{team_id}"),
                 ("get", "/tickets"), ("post", "/tickets"), ("get", "/tickets/options"), ("get", "/tickets/{ticket_id}"),
                 ("post", "/tickets/{ticket_id}/start"), ("post", "/tickets/{ticket_id}/assign"),
                 ("post", "/tickets/{ticket_id}/resolve"), ("post", "/tickets/{ticket_id}/reopen"),
                 ("post", "/tickets/{ticket_id}/messages"), ("post", "/tickets/{ticket_id}/solution"),
                 ("post", "/tickets/{ticket_id}/confirm"), ("post", "/tickets/{ticket_id}/due"),
                 ("post", "/tickets/{ticket_id}/hand-over"), ("post", "/tickets/{ticket_id}/send-back"),
                 ("post", "/tickets/{ticket_id}/move"),
                 ("get", "/devices/problems"), ("get", "/devices/{asset_id}/history"), ("post", "/devices/{asset_id}/review"),
                 ("post", "/devices/{asset_id}/ticket")}
REQUEST_BODIES = {("post", "/incidents/{incident_id}/status"): "IncidentStatusIn", ("post", "/api/v1/analytics/execute"): "AnalyticsRequest",
                  ("post", "/chat"): "ChatIn", ("post", "/auth/login"): "LoginRequest"}


def success_schema(method, path):
    responses = SPEC["paths"][path][method]["responses"]
    codes = [code for code in responses if code.startswith("2")]
    return [responses[code].get("content", {}).get("application/json", {}).get("schema") for code in codes]


def component(name):
    return SPEC["components"]["schemas"][name]


class ResponseSchemas(unittest.TestCase):
    def test_every_route_of_the_batch_answers_with_its_schema(self):
        for (method, path), (status, name) in TYPED.items():
            with self.subTest(f"{method.upper()} {path}"):
                response = SPEC["paths"][path][method]["responses"][status]
                self.assertEqual(response["content"]["application/json"]["schema"], {"$ref": f"#/components/schemas/{name}"})
                self.assertEqual([c for c in SPEC["paths"][path][method]["responses"] if c.startswith("2")], [status])

    def test_the_routes_left_out_are_exactly_the_untyped_ones(self):
        untyped = {(method, path) for path, item in SPEC["paths"].items() for method in item
                   if not any(success_schema(method, path))}
        self.assertEqual(untyped, STILL_UNTYPED)

    def test_ready_documents_its_503(self):
        self.assertEqual(SPEC["paths"]["/ready"]["get"]["responses"]["503"]["content"]["application/json"]["schema"],
                         {"$ref": "#/components/schemas/ReadyResponse"})

    def test_request_bodies_are_the_request_models_they_were(self):
        for (method, path), name in REQUEST_BODIES.items():
            with self.subTest(path):
                body = SPEC["paths"][path][method]["requestBody"]["content"]["application/json"]["schema"]
                self.assertEqual(body, {"$ref": f"#/components/schemas/{name}"})

    def test_request_schemas_keep_their_names(self):
        # FastAPI renames both schemas when two share a name (the second becomes "<Name>-Input" / "<Name>-Output" or "<module>__<Name>")
        for name in ("IncidentStatusIn", "AlertCreate", "AnalyticsRequest", "ChatIn", "LoginRequest", "InviteRequest"):
            self.assertIn(name, SPEC["components"]["schemas"])
        self.assertFalse([n for n in SPEC["components"]["schemas"] if "__" in n or n.endswith(("-Input", "-Output"))])


class SchemaDetails(unittest.TestCase):
    def test_nulls_and_timestamps_are_in_the_schema(self):
        alert = component("AlertViewResponse")["properties"]
        self.assertIn({"type": "null"}, alert["title"]["anyOf"])
        self.assertIn({"type": "null"}, alert["incident_id"]["anyOf"])
        self.assertEqual(alert["first_ts"], {"type": "string", "format": "date-time", "title": "First Ts"})
        self.assertIn("title", component("AlertViewResponse")["required"])
        self.assertIn({"type": "null"}, component("IncidentSummaryResponse")["properties"]["alert_ids"]["items"]["anyOf"])
        self.assertNotIn({"type": "null"}, component("IncidentDetailResponse")["properties"]["alert_ids"]["items"].get("anyOf", []))

    def test_every_response_model_lets_unknown_keys_through(self):
        names = [n for n in vars(models) if n.endswith("Response") and isinstance(getattr(models, n), type)]
        self.assertGreater(len(names), 40)
        for name in names:
            with self.subTest(name):
                self.assertTrue(component(name).get("additionalProperties") is True)

    def test_a_key_only_some_replies_carry_is_optional_not_required(self):
        chat = component("ChatAnswerResponse")
        self.assertEqual(sorted(chat["required"]), sorted(["answer", "language", "source", "grounding", "sources", "data_sufficient", "window"]))
        for key in ("session_state", "count", "result", "limitations", "tool_routing", "alert_id"):
            self.assertIn(key, chat["properties"])
            self.assertNotIn(key, chat["required"])
        parameters = component("AnalyticsParametersResponse")
        self.assertEqual(sorted(parameters["required"]), ["building_code", "end_date", "start_date"])
        self.assertIn("after_local", parameters["properties"])
        self.assertIn("systems", parameters["properties"])
        row = component("AnalyticsRowResponse")
        self.assertEqual(sorted(row["required"]), ["asset_code", "building_code", "canonical_values", "evidence_refs"])
        for key in ("door", "observed_at_utc", "observed_at_local", "device", "offline_incidents"):
            self.assertIn(key, row["properties"])

    def test_window_may_be_null_on_the_three_dashboard_routes(self):   # empty site, Dashboards 2.0.0
        for name in ("DashboardViewOverviewResponse", "DashboardViewTrendsResponse", "DashboardViewEquipmentHealthResponse"):
            with self.subTest(name):
                self.assertIn({"type": "null"}, component(name)["properties"]["window"]["anyOf"])
                self.assertIn("window", component(name)["required"])

    def test_aliased_names_are_the_wire_names(self):
        self.assertEqual(sorted(component("AlertDetectWindowResponse")["properties"]), ["from", "to"])
        self.assertEqual(sorted(component("DashboardViewWindowResponse")["properties"]), ["from", "hours", "to"])

    def test_freeform_parts_are_documented_as_free_form(self):
        self.assertEqual(component("IncidentEvidenceAlertResponse")["properties"]["events"]["items"], {"type": "object", "additionalProperties": True})
        self.assertEqual(component("AlertExplainResponse")["properties"]["recommendations"]["items"], {"type": "object", "additionalProperties": True})
        self.assertNotIn("type", component("LivenessItemResponse")["properties"]["connector_status"])   # any JSON value


@unittest.skipUnless(SAMPLES.is_dir(), "the redacted real samples are not in this checkout")
class RealSamples(unittest.TestCase):
    """The samples are what the running API returned (redacted). They must fit the models and come back byte for byte."""

    def check(self, name, model):
        sample = json.loads((SAMPLES / f"{name}.json").read_text(encoding="utf-8"))
        sample.pop("_meta", None)
        again = model.model_validate(sample).model_dump(mode="json", by_alias=True)
        self.assertEqual(json.dumps(again, ensure_ascii=False, separators=(",", ":")),
                         json.dumps(sample, ensure_ascii=False, separators=(",", ":")))

    def test_freshness(self):
        self.check("freshness", models.FreshnessResponse)

    def test_source_liveness(self):
        self.check("sources_liveness", models.LivenessResponse)

    def test_data_gaps(self):
        self.check("data_gaps", models.DataGapsResponse)

    def test_analytics_results(self):
        for name in ("analytics_doors", "analytics_empty", "analytics_offline"):
            with self.subTest(name):
                self.check(name, models.AnalyticsExecuteResponse)


if __name__ == "__main__":
    unittest.main()
