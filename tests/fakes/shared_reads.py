"""A scripted stand-in for the DB box's shared operational reads (``app.boxes.db.api``), patched into
``chat_reads.da`` so Chat's whole stack (answers -> ChatReadsImpl) runs with no database and no SQL text in the test.

``script`` keys: ``metric`` (row|None), ``crac`` (rows), ``camera`` (the camera_status dict), ``records`` (total, rows),
``events`` ({"alerts_raised", "critical_alerts"}), ``incidents`` (rows), ``incident_counts`` ({"open", "critical"}),
``alert`` (get_alert result), ``empty_db`` (True: overview_window raises NoDataError). Every call is recorded in ``calls``
as (name, kwargs) so a test can assert the scope the read ran in."""
from __future__ import annotations

from datetime import datetime, timezone

from app.boxes.db import api as _da

START = datetime(2026, 11, 2, 12, tzinfo=timezone.utc)
END = datetime(2026, 11, 3, 12, 0, 1, tzinfo=timezone.utc)
LAST = datetime(2026, 11, 3, 12, tzinfo=timezone.utc)


class FakeShared:
    DashboardError = _da.DashboardError
    NoDataError = _da.NoDataError

    def __init__(self, **script):
        self.script, self.calls = script, []

    def _rec(self, name, **kw):
        self.calls.append((name, kw))

    def building_id_for_code(self, cur, code):
        self._rec("building_id_for_code", code=code)
        return self.script.get("buildings", {"B7": 7}).get(code)

    def overview_window(self, cur, hours):
        self._rec("overview_window", hours=hours)
        if self.script.get("empty_db"):
            raise self.NoDataError("no data")
        return START, END, LAST

    def data_freshness(self, cur, **scope):
        self._rec("data_freshness", **scope)
        return self.script.get("freshness")

    def latest_metric_reading(self, cur, metric, needle, **scope):
        self._rec("latest_metric_reading", metric=metric, needle=needle, **scope)
        if not needle.strip():
            return None, "no_target"
        row = self.script.get("metric")
        return (row, "ok") if row else (None, "no_data")

    def latest_crac_temperature(self, cur, **scope):
        self._rec("latest_crac_temperature", **scope)
        return list(self.script.get("crac", []))

    def camera_status(self, cur, **scope):
        self._rec("camera_status", **scope)
        if self.script.get("empty_db"):
            raise self.NoDataError("no data")
        return self.script.get("camera", {"as_of": None, "offline": [], "online": 0, "unknown": []})

    def alert_record_page(self, cur, *, limit=0, **filters):
        self._rec("alert_record_page", limit=limit, **filters)
        total, rows = self.script.get("records", (0, []))
        if filters.get("rule_id") or filters.get("alert_id"):
            rows = self.script.get("alert_rows", rows)
            total = len(rows) if rows else 0
        return total, (list(rows)[:limit] if limit else [])

    def alert_event_counts(self, cur, **kw):
        self._rec("alert_event_counts", **kw)
        return dict(self.script.get("events", {"alerts_raised": 0, "critical_alerts": 0}))

    def open_incident_rows(self, cur, **kw):
        self._rec("open_incident_rows", **kw)
        return list(self.script.get("incidents", []))[: kw.get("limit", 6)]

    def open_incident_counts(self, cur, **kw):
        self._rec("open_incident_counts", **kw)
        return dict(self.script.get("incident_counts", {"open": len(self.script.get("incidents", [])), "critical": 0}))

    def get_alert(self, cur, alert_id):
        self._rec("get_alert", alert_id=alert_id)
        return self.script.get("alert", {"alert_id": alert_id})

    def names(self):
        return [name for name, _ in self.calls]
