"""Public contract of the Analytics / KPI box (docs/BLACK_BOX_ARCHITECTURE.md section 2.6). The only module other code may
import.

Moved, not redesigned (step 14): deterministic typed tools, the result envelope, the tool-answer guard and the evidence check
(R3-11: evidence lives inside Analytics) behave as before. Slots that are EMPTY on purpose: the KPI definitions / builder
(C1) and a result cache (``result_id`` exists in the envelope but is not stable, P3). Typed errors are in ``errors.py`` and
re-exported here. ``health()`` is plain data and never raises.

TRANSITIONAL, outside ``CONTRACT_VERSION``: ``DashboardQueries`` (moves to Dashboards in step 17, O1),
``execute_operational_analysis`` (the no-box fallback of Chat, goes with step 16), the module-level ``alert_evidence`` /
``incident_evidence`` (the Alerts pipeline has no box object yet, step 15) and the ``cursor=`` / ``principal=`` parameters of
``execute`` / ``equipment_health`` (a caller-owned cursor for chat; ``principal`` is the R3-3 grants path, step 12).
"""
from __future__ import annotations

from datetime import date, time
from typing import Any, Callable, Collection, Mapping, Protocol, Sequence

from app.boxes.analytics.errors import (AnalyticsAuthorizationError, AnalyticsBuildingNotFound,  # noqa: F401  (re-exported)
                                        AnalyticsDataUnavailable, ToolRegistryError)
from app.boxes.analytics.impl.canonical import execute_operational_analysis  # noqa: F401  (re-exported, transitional)
from app.boxes.analytics.impl.evidence.envelope_evidence import EnvelopeEvidenceResult  # noqa: F401  (re-exported)
from app.boxes.analytics.impl.evidence.evidence import alert_evidence, incident_evidence  # noqa: F401  (re-exported)
from app.boxes.analytics.impl.evidence.tool_answer_guard import GuardOutcome  # noqa: F401  (re-exported)
from app.boxes.analytics.impl.evidence.validation import (COMPLETE, FAILED, GROUNDING_SUPPORTED, NO_DATA,  # noqa: F401  (re-exported)
                                                          NOT_VALIDATED, PARTIAL, SCOPE, freshness_limitation,
                                                          standard_response)
from app.boxes.analytics.impl.tool_runner import AuthContext  # noqa: F401  (re-exported)
from app.boxes.analytics.impl.tools.envelope import Envelope  # noqa: F401  (re-exported)
from app.boxes.db.api import ConnectionProvider

CONTRACT_VERSION = "1.0.0"


class AnalyticsAPI(Protocol):
    def execute(self, analysis: str, start_date: date, end_date: date, *, building_code: str | None = None,
                after_local: time = time(20, 0), systems: Sequence[str] | None = None, principal: Any = None,
                authorization: Any = None, cursor: Any = None) -> dict[str, Any]:
        """``doors.after_hours`` / ``devices.offline_frequency`` over a date range, authorized first, answered in the v1
        result shape (``POST /api/v1/analytics/execute``). Raises ValueError (bad input, unknown building),
        AnalyticsAuthorizationError, AnalyticsBuildingNotFound, DbUnavailable. ``cursor``: a caller-owned dict-row cursor
        (chat); without one the box opens its own connection. ``principal`` is transitional (step 12)."""

    def equipment_health(self, hours: int, *, system_code: str | None = None, building_code: str | None = None,
                         principal: Any = None, authorization: Any = None) -> dict[str, Any]:
        """One row per asset for the last ``hours`` (1..168). Raises ValueError, AnalyticsAuthorizationError,
        AnalyticsBuildingNotFound, AnalyticsDataUnavailable."""

    def run_tool(self, name: str, args: Mapping[str, Any] | None, auth_context: AuthContext | None) -> Envelope:
        """The guarded way to run one registered tool. ALWAYS returns an Envelope (a refusal is CANNOT_COMPUTE)."""

    def tool_names(self) -> list[str]:
        """Sorted canonical names of the registered tools."""

    def agent_tools(self) -> list[dict[str, Any]]:
        """Tool descriptions for the model (sorted, stable)."""

    def alert_evidence(self, cur: Any, alert_id: int, authorized_building_codes: Collection[str] | None = None
                       ) -> dict[str, Any] | None:
        """Evidence of one alert, every row re-read from the fact tables (None = no such alert). ``cur``: caller-owned."""

    def incident_evidence(self, cur: Any, incident_id: int, authorized_building_codes: Collection[str] | None = None
                          ) -> dict[str, Any]:
        """Evidence of one incident's alerts, verified against the fact tables. ``cur``: caller-owned."""

    def validate_envelope_evidence(self, cur: Any, result: Any, *, authorized_building_codes: Collection[str] | None = None,
                                   require_read_only: bool = True, require_row_evidence: bool = True
                                   ) -> EnvelopeEvidenceResult:
        """Check every evidence reference of one tool Envelope. Never raises for bad data; fails closed."""

    def guard_tool_answer(self, *, answer: str | None, result: Any, cur: Any = None, presented: Any = None,
                          expected_fingerprint: str | None = None,
                          authorized_building_codes: Collection[str] | None = None, require_evidence: bool = True,
                          check_temporal: bool = True, attempts: int = 1) -> GuardOutcome:
        """The text about ``result`` that may be shown: the model answer only if every check passed."""

    def run_guarded_tool(self, tool_name: str, arguments: Mapping[str, Any] | None, *, cur: Any,
                         answer_fn: Callable[[dict[str, Any]], str | None] | None = None,
                         authorized_building_codes: Collection[str] | None = None,
                         require_evidence: bool = True) -> GuardOutcome:
        """Registry call -> seal -> optional model answer -> guard. Raises ToolRegistryError for an unknown tool."""

    def health(self) -> dict:
        """Plain data, never raises: {"box": "analytics", "status", "contract_version", "checks"}."""


class DashboardQueries(Protocol):
    """TRANSITIONAL (O1): the two dashboard KPI calls that still sit on the analytics use case; Dashboards owns them from
    step 17. Not under CONTRACT_VERSION."""

    def dashboard_overview(self, hours: int, *, system_code: str | None = None, building_code: str | None = None,
                           authorization: Any = None) -> dict[str, Any]: ...

    def dashboard_trends(self, hours: int, *, system_code: str | None = None, building_code: str | None = None,
                         authorization: Any = None) -> dict[str, Any]: ...


def analytics_box(db: ConnectionProvider) -> AnalyticsAPI:
    """The real implementation over the operational connections (the tools read-only cursor comes from the DB box)."""
    from app.boxes.analytics.impl.box import AnalyticsImpl   # lazy: impl imports the DTOs above
    return AnalyticsImpl(db, CONTRACT_VERSION)
