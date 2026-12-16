"""Fake Alerts box (AlertsAPI) for tests of routers and other boxes and for the contract test: no database, no rules, no model.

It keeps the input rules of the real box: an unknown rule is refused before anything is stored, an unknown asset / incident /
alert is the same typed error, an incident only moves open -> acknowledged -> resolved, and ``deliver`` sends an alert only to
the sockets whose decision is "allow" (revoking "revoke"). The stored-alert and freshness reads answer from lists, or from a
callable passed by name (``FakeAlerts(alert_detail=lambda id: ...)``), which is how router tests script one read."""
from __future__ import annotations

import asyncio

from app.boxes.alerts.errors import (AlertNotFound, DuplicateAlert, IncidentNotFound, UnknownAsset, UnknownBuilding,
                                     UnknownRule)
from . import wire_shapes

CONTRACT_VERSION = "1.0.0"
_READS = ("alert_page", "alert_detail", "alerts_after", "latest_alert_cursor", "alert_scope_map", "freshness_page",
          "source_liveness_page", "data_gap_page")
_NEXT = {"open": {"acknowledged", "resolved"}, "acknowledged": {"resolved"}, "resolved": set()}


class FakeAlerts:
    """Records every call. ``fail_with`` is raised instead of answering; ``down=True`` makes health() report down."""

    def __init__(self, *, incidents: dict | None = None, alerts: dict | None = None, rules=("HVAC_HIGH_TEMP",),
                 buildings=("MAIN-TOWER",), assets=(1,), fail_with: Exception | None = None, down: bool = False, **reads):
        self.incidents = {i: dict(v) for i, v in (incidents or {}).items()}
        self.alerts = {i: dict(v) for i, v in (alerts or {}).items()}
        self.rules, self.buildings, self.assets = set(rules), set(buildings), set(assets)
        self.fail_with, self.down, self.calls = fail_with, down, []
        self.feed_sink = None
        for name, fn in reads.items():
            if name not in _READS:
                raise TypeError("unknown read: " + name)
            setattr(self, name, fn)

    def _go(self, name, *args, **kw):
        self.calls.append((name, args, kw))
        if self.fail_with is not None:
            raise self.fail_with

    def detect(self, hours=None):
        self._go("detect", hours)
        return {"as_of": None, "window": None, "detected": 0, "new_alerts": 0, "incidents_created": 0,
                "alerts_attached": 0, "limitations": []}

    def explain_alert(self, alert_id, *, use_llm=True, persist=True):
        self._go("explain_alert", alert_id, use_llm=use_llm)
        if alert_id not in self.alerts:
            raise AlertNotFound("Alert not found")
        return wire_shapes.explain_alert(alert_id)

    def explain_incident(self, incident_id, *, use_llm=True):
        self._go("explain_incident", incident_id)
        if incident_id not in self.incidents:
            raise LookupError(f"incident {incident_id} not found")
        return {"incident": self.incidents[incident_id], "evidence": {}, "explanations": {}}

    def list_incidents(self, *, status=None, severity=None, building_code=None, system_type=None):
        self._go("list_incidents", building_code=building_code, system_type=system_type)
        if building_code not in (None, "") and building_code not in self.buildings:
            raise UnknownBuilding(f"Unknown building_code: {building_code}.")
        return [dict(v) for v in self.incidents.values()]

    def get_incident(self, incident_id):
        self._go("get_incident", incident_id)
        if incident_id not in self.incidents:
            raise IncidentNotFound("Incident not found")
        return dict(self.incidents[incident_id])

    def incident_evidence(self, incident_id):
        self._go("incident_evidence", incident_id)
        self.get_incident(incident_id)
        return wire_shapes.incident_evidence(incident_id)

    def set_incident_status(self, incident_id, status):
        self._go("set_incident_status", incident_id, status)
        if incident_id not in self.incidents:
            raise LookupError(f"incident {incident_id} not found")
        current = self.incidents[incident_id]["status"]
        if status not in _NEXT[current]:
            raise ValueError(f"cannot move incident {incident_id} from {current} to {status}")
        self.incidents[incident_id]["status"] = status
        return dict(self.incidents[incident_id])

    def create_alert(self, *, rule_id, asset_id, severity, summary, title, first_ts, last_ts, facts):
        self._go("create_alert", rule_id, asset_id)
        if rule_id not in self.rules:
            raise UnknownRule(f"Unknown rule_id. Allowed: {', '.join(sorted(self.rules))}.")
        if asset_id not in self.assets:
            raise UnknownAsset(f"Unknown asset_id {asset_id}.")
        if any((a["rule_id"], a["asset_id"], a["first_ts"]) == (rule_id, asset_id, first_ts) for a in self.alerts.values()):
            raise DuplicateAlert("An alert with the same rule_id, asset_id and first_ts already exists.")
        new_id = max(self.alerts, default=0) + 1
        self.alerts[new_id] = {"id": new_id, "rule_id": rule_id, "asset_id": asset_id, "severity": severity,
                               "summary": summary, "title": title, "first_ts": first_ts, "last_ts": last_ts}
        return dict(self.alerts[new_id])

    def alert_page(self, limit, offset, severity=None, system_code=None, status=None, building_code=None):
        self._go("alert_page", limit, offset)
        return len(self.alerts), list(self.alerts.values())[offset:offset + limit]

    def alert_detail(self, alert_id):
        self._go("alert_detail", alert_id)
        return self.alerts.get(alert_id)

    def alerts_after(self, after_id, limit=None):
        self._go("alerts_after", after_id)
        rows = [a for i, a in sorted(self.alerts.items()) if i > after_id]
        return rows if limit is None else rows[:limit]

    def latest_alert_cursor(self):
        self._go("latest_alert_cursor")
        return max(self.alerts, default=0)

    def alert_scope_map(self, alert_ids):
        self._go("alert_scope_map", alert_ids)
        return {i: {"building_id": 1, "system_code": "HVAC"} for i in alert_ids if i in self.alerts}

    def freshness_page(self, *args, **kw):
        self._go("freshness_page", *args, **kw)

    def source_liveness_page(self, *args, **kw):
        self._go("source_liveness_page", *args, **kw)

    def data_gap_page(self, *args, **kw):
        self._go("data_gap_page", *args, **kw)

    def run_freshness(self, conn, now, batch_size=250):
        self._go("run_freshness", now)
        return {"series_evaluated": 0}

    def run_asset_state(self, conn, evaluated_at):
        self._go("run_asset_state", evaluated_at)
        return {"assets_evaluated": 0}

    async def deliver(self, alerts, scopes, sink):
        self._go("deliver", [a["id"] for a in alerts])
        last_id = None
        for alert in alerts:
            scope = scopes.get(alert["id"])
            if scope is not None:
                for sid, principal in list(sink.sockets.items()):
                    decision = await asyncio.to_thread(sink.decide, principal, scope["building_id"], scope["system_code"])
                    if decision == "allow":
                        await sink.send(sid, alert)
                    elif decision == "revoke":
                        sink.sockets.pop(sid, None)
                        await sink.revoke(sid)
            last_id = alert["id"] if last_id is None else max(last_id, alert["id"])
        return last_id

    def start_feed(self, sink):
        self._go("start_feed")
        self.feed_sink = sink

    def stop_feed(self):
        self._go("stop_feed")
        self.feed_sink = None

    def health(self) -> dict:
        return {"box": "alerts", "status": "down" if self.down else "ok", "contract_version": CONTRACT_VERSION,
                "checks": [{"name": "tables", "ok": not self.down, "latency_ms": None, "message": "fake"}]}
