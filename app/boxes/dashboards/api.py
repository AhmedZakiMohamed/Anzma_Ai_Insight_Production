"""Public contract of the Dashboards & Reports box (docs/BLACK_BOX_ARCHITECTURE.md section 2.9). The only module other code may
import.

Moved, not redesigned (step 17): the dashboard KPI reads (overview, trends, summary, filter options), the per-asset equipment
health view and the scope rules of the dashboard (formerly ``AnalyticsUseCase._dashboard_scope``, O1). The SQL itself is unchanged
and now sits in the DB box (``app/boxes/db/impl/stored_reads.py`` / ``dashboard_core.py``, step 20 slice 3). Typed errors
are in ``errors.py`` and re-exported here. The ``/alerts`` routes are Alerts' (they stay in the same router file). Slots that
are EMPTY on purpose: Reports (no report code exists) and the layout builder (``app/api/dashboard_builder_api.py`` keeps its
own SQL until it is moved in a later step). ``health()`` is plain data and never raises.

``SYSTEM_TO_UI`` / ``SYSTEM_FROM_UI`` (database system code <-> the name the page uses) are owned here (G-88).
"""
from __future__ import annotations

from typing import Any, Protocol

from app.boxes.analytics.api import AnalyticsAPI
from app.boxes.dashboards.errors import (DashboardsAuthorizationError, DashboardsBuildingNotFound,  # noqa: F401  (re-exported)
                                         DashboardsError, DashboardsInvalid, DashboardsNoData, DashboardsUnavailable)
from app.boxes.db.api import ConnectionProvider
from app.boxes.identity.api import IdentityAPI

CONTRACT_VERSION = "2.0.0"   # 2.0.0: an empty site answers ``window: None`` + empty payloads instead of DashboardsNoData (MAJOR, step 4.5);
#                              1.1.0: summary() takes an optional authorization (MINOR, step 22b, G-5)

SYSTEM_TO_UI = {"HVAC": "HVAC", "NETWORKING": "NETWORK", "ACCESS_CONTROL": "ACCESS", "CCTV": "CCTV", "FIRE_ALARM": "FIRE_ALARM"}
SYSTEM_FROM_UI = {v: k for k, v in SYSTEM_TO_UI.items()} | {k: k for k in SYSTEM_TO_UI}


class DashboardsAPI(Protocol):
    def filter_options(self, authorization: Any = None) -> dict:
        """The page's filter choices; a restricted ``authorization`` (rbac Authorization) gets only its scope.
        An empty site (no telemetry, no events) gives ``data_start`` / ``data_end_exclusive`` null. Raises DashboardsUnavailable."""

    def summary(self, *, system_type: str | None = None, building_id: int | None = None, start_time: str | None = None,
                end_time: str | None = None, authorization: Any = None) -> dict:
        """The legacy validated KPI summary (``GET /dashboard/summary``). ``authorization`` None = auth off / deployment token:
        unchanged. Set: the scope is checked again (DashboardsAuthorizationError) and a non-unrestricted caller gets
        ``data_start`` / ``data_end_exclusive`` null, and ``start_time`` / ``end_time_exclusive`` null when it did not send them
        (the KPIs still use the default window). Raises DashboardsAuthorizationError, DashboardsInvalid (a ValueError; also
        DashboardsNoData), DashboardsUnavailable."""

    def overview(self, hours: int, *, system_code: str | None = None, building_code: str | None = None,
                 authorization: Any = None) -> dict:
        """System tiles, KPI cards and incident bars for the last ``hours`` (1..168) up to the latest stored record.
        ``system_code`` is a database code; ``authorization`` None = auth off / deployment token. An empty site (no telemetry,
        no events) answers ``window`` None with empty lists (the building is not checked then). Raises
        DashboardsAuthorizationError, DashboardsBuildingNotFound, DashboardsInvalid, DashboardsUnavailable."""

    def trends(self, hours: int, *, system_code: str | None = None, building_code: str | None = None,
               authorization: Any = None) -> dict:
        """Time series for the page's charts. Same arguments and errors as ``overview``."""

    def equipment_health(self, hours: int, *, system_code: str | None = None, building_code: str | None = None,
                         authorization: Any = None) -> dict:
        """{"window", "items"}: one row per asset, worst first, system names as the page uses them. ``window`` None and no
        items on an empty site. Raises DashboardsAuthorizationError, DashboardsBuildingNotFound, DashboardsInvalid,
        DashboardsUnavailable."""

    def health(self) -> dict:
        """Plain data, never raises: {"box": "dashboards", "status", "contract_version", "checks"}."""


def dashboards_box(db: ConnectionProvider, analytics: AnalyticsAPI, identity: IdentityAPI) -> DashboardsAPI:
    """The real implementation over the operational connections (health only), the Analytics box (equipment health) and the Identity
    box (the filter options narrowed to the caller's scope)."""
    from app.boxes.dashboards.impl.box import DashboardsImpl   # lazy: impl imports the types above
    return DashboardsImpl(db, analytics, identity, CONTRACT_VERSION)
