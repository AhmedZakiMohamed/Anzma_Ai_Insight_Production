"""Public contract of the Alerts & Incidents box (docs/BLACK_BOX_ARCHITECTURE.md section 2.7). The only module other code
may import.

Moved, not redesigned (step 15): the alert rules, incident grouping, the detect / explain pipeline, grounding and
recommendations, the freshness / asset-state jobs, the stored-alert reads behind the dashboard, the stream replay and the
freshness endpoints, and the live-alert feed loop with its per-delivery scope decision. The Socket.IO server object and the ASGI
composition stay in the shell: the shell hands the box a ``LiveSink`` and the box decides what is sent to whom. Typed errors
are in ``errors.py`` and re-exported here. Incident presentation (C5, Ahmed) is an EMPTY slot. ``health()`` is plain data.

TRANSITIONAL, outside ``CONTRACT_VERSION``: the re-exported ``alert_config`` and ``recommendations`` modules (Chat still reads
the thresholds and the playbook directly, step 16), ``alert_view`` (the row shape the page and the feed
use; ``SYSTEM_TO_UI`` is owned by the Dashboards box since step 17, G-88) and ``run_freshness`` / ``run_asset_state`` (a
caller-owned connection, for ``scripts/freshness_job.py``).
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, MutableMapping, Protocol, TypedDict

from app.boxes.alerts.errors import (AlertNotFound, AlertsError, DuplicateAlert, IncidentNotFound,  # noqa: F401  (re-exported)
                                     UnknownAsset, UnknownBuilding, UnknownRule)
from app.boxes.alerts.impl import alert_config, recommendations  # noqa: F401  (re-exported, transitional)
from app.boxes.alerts.impl.alert_view import alert_view  # noqa: F401  (re-exported)
from app.boxes.analytics.api import AnalyticsAPI
from app.boxes.config.api import LoopSettings
from app.boxes.db.api import (AlertScope, ConnectionProvider, DataGapPage, FreshnessPage,  # noqa: F401  (re-exported)
                              SourceLivenessPage)
from app.boxes.model.api import ModelAPI

CONTRACT_VERSION = "1.0.0"


class StoredAlert(TypedDict):
    """One stored alert as the DB box returns it (G-86; a plain dict at run time, ``alert_view`` shapes it for the page)."""
    id: int
    rule_id: str
    detection_method: str
    severity: str
    status: str
    title: str | None
    summary: str
    first_ts: datetime
    last_ts: datetime
    detected_ts: datetime
    incident_id: int | None
    asset_id: int
    asset_name: str
    zone: str
    system: str                 # database system code (HVAC, NETWORKING, ...)


class StoredAlertDetail(StoredAlert):
    evidence: Any
    explanation: Any
    explanation_source: str | None


class LiveSink(Protocol):
    """What the shell gives the box for live delivery (Socket.IO today). The box decides who gets which alert."""

    sockets: MutableMapping[str, Any]     # connection id -> principal (None = auth off); the shell fills and clears it

    def decide(self, principal: Any, building_id: int, system_code: str) -> str:
        """Identity's alert delivery decision: "allow", "scope", "revoke" or "unavailable". May hit the database."""

    async def send(self, sid: str, alert: dict) -> None:
        """Emit ``new_alert`` to one connection."""

    async def revoke(self, sid: str) -> None:
        """Disconnect one connection."""


class AlertsAPI(Protocol):
    # ---- detection and explanations (each opens its own connection and commits as the old handlers did)
    def detect(self, hours: int | None = None) -> dict:
        """Run the rules over the stored data and group new alerts into incidents. Safe to repeat. Raises DbUnavailable."""

    def explain_alert(self, alert_id: int, *, use_llm: bool = True, persist: bool = True) -> dict:
        """Grounding-checked explanation of one stored alert. Raises AlertNotFound (a LookupError), DbUnavailable."""

    def explain_incident(self, incident_id: int, *, use_llm: bool = True) -> dict:
        """One explanation per alert of the incident, with verified evidence. Raises LookupError, DbUnavailable."""

    # ---- incidents
    def list_incidents(self, *, status: str | None = None, severity: str | None = None,
                       building_code: str | None = None, system_type: str | None = None) -> list[dict]:
        """Ranked incidents. ``system_type`` is a database system code. Raises UnknownBuilding (a ValueError) for a
        building code that is not registered (an empty string is passed on unchecked, as before)."""

    def get_incident(self, incident_id: int) -> dict:
        """Raises IncidentNotFound (a LookupError)."""

    def incident_evidence(self, incident_id: int) -> dict:
        """Verified evidence of the incident's alerts (through the Analytics box). Raises IncidentNotFound."""

    def set_incident_status(self, incident_id: int, status: str) -> dict:
        """open -> acknowledged -> resolved (resolved is final); its alerts follow. Raises LookupError (unknown incident)
        and ValueError (illegal move): both are the engine's own and mapped 404 / 409 at the edge."""

    # ---- manual alert
    def create_alert(self, *, rule_id: str, asset_id: int, severity: str, summary: str, title: str | None,
                     first_ts: datetime, last_ts: datetime, facts: dict[str, Any]) -> dict:
        """Legacy ``POST /alerts``: store one alert and group it. The caller has validated the shapes. Raises UnknownRule,
        UnknownAsset, DuplicateAlert (all ValueErrors), DbUnavailable."""

    # ---- stored-alert reads (typed dict rows, ``StoredAlert``; ``alert_view`` shapes them)
    def alert_page(self, limit: int, offset: int, severity: str | None = None, system_code: str | None = None,
                   status: str | None = None, building_code: str | None = None) -> tuple[int, list[StoredAlert]] | None:
        """Newest first, with the total; None = unknown building code. Raises DbUnavailable."""

    def alert_detail(self, alert_id: int) -> StoredAlertDetail | None: ...

    def alerts_after(self, after_id: int, limit: int | None = None) -> list[StoredAlert]:
        """Oldest first after ``after_id`` (the stream replay and the live feed)."""

    def latest_alert_cursor(self) -> int: ...

    def alert_scope_map(self, alert_ids: list[int]) -> dict[int, AlertScope]:
        """Stored building / system scope per alert id (live delivery)."""

    # ---- freshness views (raw database rows, typed in the DB box api; None = unknown building code)
    def freshness_page(self, building_code, source_code, asset_code, metric_code, state, limit, offset,
                       validate_building=False, system_type_code=None) -> FreshnessPage | None: ...

    def source_liveness_page(self, building_code, source_code, state, limit, offset,
                             validate_building=False) -> SourceLivenessPage | None: ...

    def data_gap_page(self, building_code, source_code, asset_code, cause, since, status, limit, offset,
                      validate_building=False, system_type_code=None) -> DataGapPage | None: ...

    # ---- jobs (caller-owned connection; scripts/freshness_job.py)
    def run_freshness(self, conn: Any, now: datetime, batch_size: int = 250) -> dict: ...

    def run_asset_state(self, conn: Any, evaluated_at: datetime) -> dict: ...

    # ---- live feed
    async def deliver(self, alerts: list[dict], scopes: dict[int, dict], sink: LiveSink) -> int | None:
        """Send each alert only to the connections allowed to see its stored asset; returns the highest alert id handled."""

    def start_feed(self, sink: LiveSink) -> None:
        """Start the background loop: detect every DETECT_INTERVAL s, poll for new alerts, deliver them. Call from a running
        event loop. A second call while it runs does nothing."""

    def stop_feed(self) -> None: ...

    def health(self) -> dict:
        """Plain data, never raises: {"box": "alerts", "status", "contract_version", "checks"}."""


def alerts_box(db: ConnectionProvider, model: ModelAPI, analytics: AnalyticsAPI, loops: LoopSettings) -> AlertsAPI:
    """The real implementation over the operational connections, the Model and Analytics boxes and the loop intervals."""
    from app.boxes.alerts.impl.box import AlertsImpl   # lazy: impl imports the types above
    return AlertsImpl(db, model, analytics, loops, CONTRACT_VERSION)
