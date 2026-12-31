"""Public contract of the Analytics / KPI box (docs/BLACK_BOX_ARCHITECTURE.md section 2.6). The only module other code may
import.

Moved, not redesigned (step 14): deterministic typed tools, the result envelope, the tool-answer guard and the evidence check
(R3-11: evidence lives inside Analytics) behave as before. Slots that are EMPTY on purpose: the KPI definitions / builder
(C1) and a result cache (``result_id`` exists in the envelope but is not stable, P3). Typed errors are in ``errors.py`` and
re-exported here. ``health()`` is plain data and never raises.

TRANSITIONAL, outside ``CONTRACT_VERSION``: ``ChatReads`` (Chat's
fixed read-only fallback queries, moved out of Chat in step 16 so Chat runs no SQL; O2), the ``cursor=`` parameter of
``execute`` (a caller-owned cursor, no app caller since step 16). The ``principal=`` parameter (the R3-3 grants path) was removed in step 12. ``execute_operational_analysis`` (Chat's no-box fallback) is no longer re-exported (step 16, G-70), nor are the module-level ``alert_evidence`` / ``incident_evidence`` (the Alerts pipeline takes the box, G-70 closed).
"""
from __future__ import annotations

from datetime import date, time
from typing import Any, Callable, Collection, ContextManager, Mapping, Protocol, Sequence

from app.boxes.analytics.errors import (AnalyticsAuthorizationError, AnalyticsBuildingNotFound,  # noqa: F401  (re-exported)
                                        AnalyticsDataUnavailable, DeviceError, ToolRegistryError)
from app.boxes.analytics.impl.device_problems import (device_for_ticket, device_history, device_problems,  # noqa: F401
                                                      link_device_ticket, review_device)
from app.boxes.analytics.impl.evidence.envelope_evidence import EnvelopeEvidenceResult  # noqa: F401  (re-exported)
from app.boxes.analytics.impl.evidence.tool_answer_guard import GuardOutcome  # noqa: F401  (re-exported)
from app.boxes.analytics.impl.evidence.validation import (COMPLETE, FAILED, GROUNDING_SUPPORTED, NO_DATA,  # noqa: F401  (re-exported)
                                                          NOT_VALIDATED, PARTIAL, SCOPE, freshness_limitation,
                                                          standard_response)
from app.boxes.analytics.impl.tool_runner import AuthContext  # noqa: F401  (re-exported)
from app.boxes.analytics.impl.tools.envelope import Envelope  # noqa: F401  (re-exported)
from app.boxes.config.api import AnalyticsSettings
from app.boxes.db.api import ConnectionProvider

BuildingIdLookup = Callable[[str], int | None]
"""A building code -> its id, or None when unknown. The Container hands the box Identity's ``building_id`` (Analytics may not import
Identity, G-170); the optional factory argument is not part of ``AnalyticsAPI``, so ``CONTRACT_VERSION`` stays 1.0.0 (section 6)."""

CONTRACT_VERSION = "1.1.0"   # 1.1.0: Device problems (device_problems, device_history, review_device, device_for_ticket, link_device_ticket, DeviceError; MINOR, additive)


class AnalyticsAPI(Protocol):
    def execute(self, analysis: str, start_date: date, end_date: date, *, building_code: str | None = None,
                after_local: time = time(20, 0), systems: Sequence[str] | None = None,
                authorization: Any = None, cursor: Any = None) -> dict[str, Any]:
        """``doors.after_hours`` / ``devices.offline_frequency`` over a date range, authorized first, answered in the v1
        result shape (``POST /api/v1/analytics/execute``). Raises ValueError (bad input, unknown building),
        AnalyticsAuthorizationError, AnalyticsBuildingNotFound, DbUnavailable. ``cursor``: a caller-owned dict-row cursor
        (no app caller since step 16); without one the box opens its own connection. ``authorization`` is the Identity scope; a caller identity without a
        scope is refused."""

    def equipment_health(self, hours: int, *, system_code: str | None = None, building_code: str | None = None,
                         authorization: Any = None) -> dict[str, Any]:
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


class ChatReadSession(Protocol):
    """TRANSITIONAL (step 16, O2): the fixed read-only reads behind Chat's deterministic answers, all on one cursor of the
    operational connection and inside ONE scope (step 3). No SQL here: each read is a shared function of the DB box that the
    Dashboard or the Alerts API also calls. Not under CONTRACT_VERSION: goes when the owner removes the fallbacks (O2)."""

    unknown_building: bool                                                          # the requested building code does not exist

    def system_allowed(self, system_code: str) -> bool: ...
    def metric_latest(self, metric_name: str, needle: str) -> tuple[dict | None, str]: ...   # (row, "ok"|"no_data"|"no_target")
    def camera_status(self) -> dict: ...                          # {"as_of", "offline": [rows], "online": n, "unknown": [names]}
    def alert_records(self, *, severity: str | None = None, statuses: list[str] | None = None, hours: int | None = None,
                      limit: int = 0, system_code: str | None = None) -> tuple[int, list[dict], Any]: ...   # (total, rows, window)
    def alert_event_counts(self, hours: int, system_code: str | None = None) -> dict | None: ...   # Dashboard KPIs, None = no data
    def open_incidents(self) -> list[dict]: ...                                     # at most 6, most severe first
    def open_incident_count(self) -> int: ...                                       # the Dashboard "Open incidents" value
    def crac_latest_temperature(self) -> list[dict]: ...                            # 0 or 1 row
    def latest_high_temp_alert(self, asset_id: int) -> list[dict]: ...              # 0 or 1 row
    def get_alert(self, alert_id: int) -> dict | None: ...                          # None also when outside the scope
    def data_freshness(self) -> dict | None: ...                 # {"latest_by_system": {code: ts}, "<kind>_stale_s"}, scoped
    def name_lexicon(self) -> list[str]: ...                                         # all asset/zone names, unscoped, verifier detection only


class ChatReads(Protocol):
    """TRANSITIONAL (step 16, O2), implemented by the Analytics box next to ``AnalyticsAPI``."""

    def chat_reads(self, *, building_code: str | None = None, allowed_systems: Sequence[str] | None = None
                   ) -> ContextManager[ChatReadSession]:
        """Open one operational connection and cursor for the session's reads, bound to a scope. Raises the DB box's errors
        (``OPERATIONAL_ERRORS``, ``DbUnavailable``) unchanged."""


def analytics_box(db: ConnectionProvider, building_id: BuildingIdLookup | None = None,
                  settings: AnalyticsSettings | None = None) -> AnalyticsAPI:
    """The real implementation over the operational connections (the tools read-only cursor comes from the DB box).
    ``building_id`` = the building lookup the scope checks use (the Container passes Identity's); None = the DB box's own.
    ``settings`` (G-71; the Container passes ``settings.analytics``): the box then builds its OWN tool registry and coverage
    provider NOW, once; an unreadable or malformed attestation file raises ``CoverageConfigError`` here (startup), not on the
    first tool call, and later environment changes are ignored. None = the process-wide default registry, filled on first use
    from the environment (tests, scripts). The factory is not part of the Protocol, so no ``CONTRACT_VERSION`` change."""
    from app.boxes.analytics.impl.box import AnalyticsImpl   # lazy: impl imports the DTOs above
    registry = None
    if settings is not None:
        from app.boxes.analytics.impl.tools.default_tools import register_default_tools
        from app.boxes.analytics.impl.tools.production_coverage import coverage_provider_from_file
        from app.boxes.analytics.impl.tools.registry import ToolRegistry
        registry = ToolRegistry()
        register_default_tools(registry, coverage_provider=coverage_provider_from_file(settings.coverage_attestations_file))
    return AnalyticsImpl(db, CONTRACT_VERSION, registry, building_id=building_id)
