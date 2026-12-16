"""The smallest VALID shapes of what the boxes return on the routes that declare response models
(``app/api/operational_response_models.py``): every key the real producer always emits, none of the optional ones.

The test doubles (``FakeAlerts``, ``FakeAnalytics``, ``FakeDashboards``) and the wiring tests use these instead of stubs such as ``{}``,
``{"answer": "x"}`` or ``{"id": 7, "status": "open"}``: a response model refuses a body that lacks a key the real box always sends
(FastAPI answers 500), so a stub that does not look like the real thing would test the stub, not the route. The realistic payloads
(real producers, every analysis type, every chat path) are in ``tests/unit/test_response_models_ops_characterisation.py``."""
from __future__ import annotations


def incident(incident_id: int = 7, status: str = "open", **kw) -> dict:
    """One incident as ``GET /incidents/{id}`` returns it (a list row plus ``recommended_actions``)."""
    row = {"id": incident_id, "title": "High temperature at Server Room", "severity": "critical", "status": status,
           "first_ts": "2026-12-01T08:00:00+00:00", "last_ts": "2026-12-01T08:30:00+00:00",
           "grouping_rule": "same_asset_or_system_within_15_min", "location_id": 1, "zone": "Server Room", "building": "Main Tower",
           "alert_ids": [1], "rank": 1, "recommended_actions": []}
    row.update(kw)
    return row


def incident_evidence(incident_id: int = 7) -> dict:
    return {"incident_id": incident_id, "alerts": [], "total": 0, "verified": 0, "unverified": []}


def explain_alert(alert_id: int = 1) -> dict:
    """``POST /alerts/{id}/explain`` when the alert has no stored evidence (the 'no_data' outcome)."""
    return {"answer": "The database does not hold enough evidence to explain this alert.", "language": "en", "tool_used": "explain_alert",
            "model_used": None, "ai_source": "rules", "data_sufficiency": "no_data", "window": None, "evidence": [],
            "references": {"assets": [1], "incidents": []},
            "validation": {"status": "not_validated", "scope": "grounding", "checks_run": [], "errors": [], "attempts": 0},
            "limitations": [], "recommendations": [], "probable_causes": [], "evidence_verification": None}


def analytics_result(tool: str = "doors.after_hours", **kw) -> dict:
    """``POST /api/v1/analytics/execute``: a PARTIAL result with no rows (what a building without mapped sources returns)."""
    body = {"result_id": "res_0", "tool": tool,
            "parameters": {"start_date": "2026-11-02", "end_date": "2026-11-02", "building_code": None},
            "generated_at": "2026-12-13T09:00:00Z", "data_as_of": None, "source_ids": [], "canonical_source_ids": [], "trace_id": "t0",
            "query_version": "0.1", "canonical_query_version": "1", "canonical_result_ids": [], "status": "PARTIAL", "complete": None,
            "canonical_complete": False, "completeness": "UNKNOWN", "quality": "SOURCE_RECORDS", "truncated": False,
            "columns": [{"key": "building_code", "type": "string"}], "canonical_columns": [], "rows": [], "total_rows": 0,
            "limitations": [], "limitation_codes": [], "limitation_details": []}
    body.update(kw)
    return body


def chat_reply(answer: str = "fake", **kw) -> dict:
    body = {"answer": answer, "language": "en", "source": "RULES", "grounding": {"passed": False}, "sources": [],
            "data_sufficient": False, "window": None}
    body.update(kw)
    return body


WINDOW = {"from": "2026-12-01T00:00:00Z", "to": "2026-12-02T00:00:00Z", "hours": 24}
OVERVIEW = {"window": {**WINDOW, "as_of": "2026-12-02T00:00:00Z", "reference": "latest stored record"}, "systems": [], "kpis": [],
            "incident_bars": []}
TRENDS = {"window": dict(WINDOW), "bucket_minutes": 60, "buckets": [], "events_by_system": {}, "hvac_avg_temp": [], "bandwidth_avg": [],
          "bandwidth_peak": [], "bandwidth_unit": "%", "access_granted": None, "access_denied": None,
          "top_assets": {"labels": [], "values": []}}
_KPI = {"value": None, "unit": "assets"}
SUMMARY = {"filters": {"system_type": None, "building_id": None, "start_time": None, "end_time_exclusive": None, "data_start": None,
                       "data_end_exclusive": None},
           "kpis": {"monitored_assets": dict(_KPI),
                    "healthy_assets_pct": {**_KPI, "status_counts": {"normal": 0, "warning": 0, "critical": 0, "no_data": 0, "unknown": 0}},
                    "alerts_raised": dict(_KPI), "critical_alerts": dict(_KPI), "alert_rate_per_hour": dict(_KPI),
                    "avg_zone_temp": dict(_KPI), "avg_packet_loss": dict(_KPI),
                    "heartbeat_compliance": {**_KPI, "received": 0, "expected": 0}}}
FILTERS = {"systems": [], "buildings": [], "data_start": None, "data_end_exclusive": None}
EQUIPMENT = {"window": dict(WINDOW), "items": []}
