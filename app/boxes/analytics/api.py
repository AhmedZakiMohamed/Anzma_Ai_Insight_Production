"""Public contract of the Analytics / KPI box (docs/BLACK_BOX_ARCHITECTURE.md section 2.6). The only module other code may
import.

Moved, not redesigned (step 14): deterministic typed tools, the result envelope, the tool-answer guard and the evidence check
(R3-11: evidence lives inside Analytics) behave as before. Slots that are EMPTY on purpose: the KPI definitions / builder
(C1) and a result cache (``result_id`` exists in the envelope but is not stable, P3). Typed errors are in ``errors.py`` and
re-exported here. ``health()`` is plain data and never raises.

TRANSITIONAL, outside ``CONTRACT_VERSION``: ``DashboardQueries`` (moves to Dashboards in step 17, O1), ``ChatReads`` (Chat's
fixed read-only fallback queries, moved out of Chat in step 16 so Chat runs no SQL; O2), the module-level ``alert_evidence`` /
``incident_evidence`` (the Alerts pipeline has no box object yet, step 15) and the ``cursor=`` / ``principal=`` parameters of
``execute`` / ``equipment_health`` (``cursor``: a caller-owned cursor, no app caller since step 16; ``principal`` is the R3-3
grants path, step 12). ``execute_operational_analysis`` (Chat's no-box fallback) is no longer re-exported (step 16, G-70).
"""
from __future__ import annotations

from datetime import date, time
from typing import Any, Callable, Collection, ContextManager, Mapping, Protocol, Sequence

from app.boxes.analytics.errors import (AnalyticsAuthorizationError, AnalyticsBuildingNotFound,  # noqa: F401  (re-exported)
                                        AnalyticsDataUnavailable, ToolRegistryError)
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
        (no app caller since step 16); without one the box opens its own connection. ``principal`` is transitional (step 12)."""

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


class ChatReadSession(Protocol):
    """TRANSITIONAL (step 16, O2): the fixed read-only queries behind Chat's deterministic fallbacks, all on one cursor of the
    operational connection. Rows are dicts with the column names of the old queries. Not under CONTRACT_VERSION: goes when
    the owner removes the fallbacks (O2) or step 20 moves them behind the DB box."""

    def metric_latest(self, metric_name: str, needle: str) -> tuple[dict | None, str]: ...   # (row, "ok"|"no_data"|"no_target")
    def camera_status_as_of(self) -> Any: ...                                       # latest camera status event time or None
    def offline_cameras(self) -> list[dict]: ...
    def count_alerts(self, *, severity: str | None = None, open_only: bool = False, hours: int | None = None) -> int: ...
    def open_incidents(self) -> list[dict]: ...                                     # at most 6, most severe first
    def open_incident_count(self) -> int: ...
    def crac_latest_temperature(self) -> list[dict]: ...                            # 0 or 1 row
    def latest_high_temp_alert(self, asset_id: int) -> list[dict]: ...              # 0 or 1 row
    def get_alert(self, alert_id: int) -> dict | None: ...


class ChatReads(Protocol):
    """TRANSITIONAL (step 16, O2), implemented by the Analytics box next to ``AnalyticsAPI``."""

    def chat_reads(self) -> ContextManager[ChatReadSession]:
        """Open one operational connection and cursor (as the chat route did) for the session's queries. Raises the DB
        box's errors (``OPERATIONAL_ERRORS``, ``DbUnavailable``) unchanged."""


def analytics_box(db: ConnectionProvider) -> AnalyticsAPI:
    """The real implementation over the operational connections (the tools read-only cursor comes from the DB box)."""
    from app.boxes.analytics.impl.box import AnalyticsImpl   # lazy: impl imports the DTOs above
    return AnalyticsImpl(db, CONTRACT_VERSION)
