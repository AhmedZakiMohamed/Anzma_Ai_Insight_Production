"""
pipeline.py (Day 2): the end-to-end workflow in one function.
Stored facts -> alert detection -> incidents -> evidence -> explanation -> grounding check -> recommendations.
Everything reads/writes through db_adapter / incident_engine / evidence; the Alerts box calls this and passes the Analytics
box as ``analytics`` (G-70). Without one (scripts, integration tests that have no box) the module-level evidence functions
of the Analytics api are used: transitional.
A lost or unreachable database raises db_adapter.DatabaseUnavailable (map it to 503 DATA_UNAVAILABLE).
"""
from datetime import datetime, timedelta, timezone

from app.boxes.alerts.impl import alert_config as cfg
from app.boxes.alerts.impl import alert_engine
from app.boxes.alerts.errors import DuplicateAlert, UnknownAsset
from app.adapters.database import db_adapter as da
from app.boxes.analytics.api import AnalyticsAPI, alert_evidence, incident_evidence
from app.boxes.alerts.impl import incident_engine as inc
from app.boxes.alerts.impl import alert_validation as val
from app.boxes.model.api import ModelAPI
from app.boxes.alerts.impl.asset_state import alert_evidence_context


@da.guard
def detect(cur, hours=None):
    """Run the rules over the stored facts and store new alerts, then group alerts into incidents. Safe to re-run.

    "Now" is the latest stored record, not the wall clock: `as_of` says so explicitly and `limitations` repeats it."""
    end = da.latest_ts(cur)
    if end is None:
        return {"as_of": None, "window": None, "detected": 0, "new_alerts": 0, "incidents_created": 0,
                "alerts_attached": 0, "limitations": ["The database holds no telemetry or events yet."]}
    start = end - timedelta(hours=hours) if hours else end - timedelta(days=30)
    alerts = alert_engine.run_engine(cur, start, end)
    new_ids = da.store_alerts(cur, alerts)
    grouped = inc.assign_incidents(cur)
    return {"as_of": end.isoformat(), "window": {"from": start, "to": end}, "detected": len(alerts),
            "new_alerts": len(new_ids), "incidents_created": grouped["created"],
            "alerts_attached": grouped["attached"], "limitations": [val.freshness_limitation(end)]}


def find_alert(cur, alert_id):
    """The stored alert, or None (the Alerts box checks before it explains)."""
    return da.get_alert(cur, alert_id)


def create_alert(cur, *, rule_id, asset_id, severity, summary, title, first_ts, last_ts, facts):
    """Store one alert by hand (same table, same shape as the rule engine's alerts) and group it into an incident.
    Moved unchanged from ``POST /alerts`` in ``app/main.py``; the caller has checked the rule (``cfg.RULES``) and commits.
    Returns the new alert id. Raises UnknownAsset, DuplicateAlert."""
    rule = cfg.RULES[rule_id]
    asset = da.get_asset(cur, asset_id)
    if asset is None:
        raise UnknownAsset(f"Unknown asset_id {asset_id}.")
    new_ids = da.store_alerts(cur, [{
        "rule_id": rule_id,
        "detection_method": rule["method"],              # taken from the rule, never from the client
        "severity": severity,
        "asset_id": asset_id,
        "title": title or f"{rule['title']} - {asset['name']}",
        "summary": summary,
        "first_ts": first_ts,
        "last_ts": last_ts,
        "detected_ts": datetime.now(timezone.utc),
        "evidence": {"thresholds": {}, "facts": facts, "event_count": 0, "events": [], "source": "manual"},
    }])
    if not new_ids:                                        # store_alerts skips duplicates silently
        raise DuplicateAlert("An alert with the same rule_id, asset_id and first_ts already exists.")
    inc.assign_incidents(cur)                              # same grouping the detector uses
    return new_ids[0]


@da.guard
def explain_alert(cur, alert_id, use_llm=True, persist=True, provider: ModelAPI | None = None,
                  analytics: AnalyticsAPI | None = None):
    """Explanation + grounding check + recommendations for one stored alert.

    By default the response is saved on the alert. Callers that only need an ephemeral explanation can pass
    ``persist=False``.
    The evidence rows are re-read from the fact tables first; an unverified row stops the explanation."""
    alert = da.get_alert(cur, alert_id)
    if alert is None:
        raise LookupError(f"alert {alert_id} not found")
    asset = da.get_asset(cur, alert["asset_id"])
    verification = (analytics.alert_evidence if analytics is not None else alert_evidence)(cur, alert_id)
    alert["_g3_evidence"] = alert_evidence_context(cur, alert)
    response = val.explain_alert(alert, asset, use_llm=use_llm, verification=verification,
                                 as_of=da.latest_ts(cur), provider=provider)
    if persist:
        da.save_explanation(cur, alert_id, response)
    return response


@da.guard
def explain_incident(cur, incident_id, use_llm=True, provider: ModelAPI | None = None,
                     analytics: AnalyticsAPI | None = None):
    """One grounding-checked explanation per alert of the incident, plus verified evidence and merged recommendations."""
    incident = inc.get_incident(cur, incident_id)
    if incident is None:
        raise LookupError(f"incident {incident_id} not found")
    return {"incident": incident,
            "evidence": (analytics.incident_evidence if analytics is not None else incident_evidence)(cur, incident_id),
            "explanations": {a: explain_alert(cur, a, use_llm, provider=provider, analytics=analytics)
                             for a in incident["alert_ids"]}}
