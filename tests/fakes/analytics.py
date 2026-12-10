"""Fake Analytics box (AnalyticsAPI) for tests of routers and other boxes and for the contract test: no database, no tools.

It enforces the same input rules as the real box (date order, supported analysis, hours range) and refuses a tool call
without a trusted AuthContext with a CANNOT_COMPUTE envelope, like ``run_tool``."""
from __future__ import annotations

from app.boxes.analytics.api import AuthContext
from app.boxes.analytics.impl.tools.envelope import Limitation, LimitationCode, cannot_compute

CONTRACT_VERSION = "1.0.0"
TOOLS = ["devices.offline_frequency", "doors.after_hours", "maintenance.candidates"]


class FakeAnalytics:
    """Records every call. ``fail_with`` is raised instead of answering; ``down=True`` makes health() report down."""

    def __init__(self, result: dict | None = None, *, fail_with: Exception | None = None, down: bool = False):
        self.result = result if result is not None else {"status": "COMPLETE", "rows": [], "total_rows": 0}
        self.fail_with, self.down, self.calls = fail_with, down, []

    def _go(self, name, *args, **kw):
        self.calls.append((name, args, kw))
        if self.fail_with is not None:
            raise self.fail_with

    def execute(self, analysis, start_date, end_date, *, building_code=None, after_local=None, systems=None,
                principal=None, authorization=None, cursor=None):
        self._go("execute", analysis, start_date, end_date, building_code=building_code, systems=systems)
        if end_date < start_date:
            raise ValueError("end_date must be on or after start_date")
        if analysis not in {"doors.after_hours", "devices.offline_frequency"}:
            raise ValueError(f"unsupported analysis: {analysis}")
        return self.result

    def equipment_health(self, hours, *, system_code=None, building_code=None, principal=None, authorization=None):
        self._go("equipment_health", hours)
        if not 1 <= hours <= 168:
            raise ValueError("hours must be between 1 and 168.")
        return {"start": None, "last": None, "items": []}

    def run_tool(self, name, args, auth_context):
        self._go("run_tool", name)
        if not isinstance(auth_context, AuthContext):
            return cannot_compute(tool=str(name), query_version="1", parameters={}, limitation=Limitation(
                LimitationCode.BUILDING_NOT_AUTHORIZED, "No trusted authorization context was supplied."))
        return cannot_compute(tool=str(name), query_version="1", parameters=dict(args or {}),
                              limitation=Limitation(LimitationCode.TOOL_UNAVAILABLE, "Unknown tool."))

    def tool_names(self):
        return list(TOOLS)

    def agent_tools(self):
        return [{"name": name} for name in TOOLS]

    def alert_evidence(self, cur, alert_id, authorized_building_codes=None):
        self._go("alert_evidence", alert_id)
        return None

    def incident_evidence(self, cur, incident_id, authorized_building_codes=None):
        self._go("incident_evidence", incident_id)
        return {"incident_id": incident_id, "alerts": [], "total": 0, "verified": 0, "unverified": []}

    def validate_envelope_evidence(self, cur, result, *, authorized_building_codes=None, require_read_only=True,
                                   require_row_evidence=True):
        raise NotImplementedError("not needed by the fake's users")

    def guard_tool_answer(self, **kwargs):
        raise NotImplementedError("not needed by the fake's users")

    def run_guarded_tool(self, tool_name, arguments, *, cur, answer_fn=None, authorized_building_codes=None,
                         require_evidence=True):
        raise NotImplementedError("not needed by the fake's users")

    def health(self) -> dict:
        return {"box": "analytics", "status": "down" if self.down else "ok", "contract_version": CONTRACT_VERSION,
                "checks": [{"name": "tables", "ok": not self.down, "latency_ms": None, "message": "fake"}]}
