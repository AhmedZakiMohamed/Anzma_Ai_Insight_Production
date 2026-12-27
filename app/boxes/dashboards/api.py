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

from typing import Any, Protocol, Sequence

from app.boxes.analytics.api import AnalyticsAPI
from app.boxes.dashboards.errors import (DashboardsAuthorizationError, DashboardsBuildingNotFound,  # noqa: F401  (re-exported)
                                         DashboardsError, DashboardsInvalid, DashboardsNoData, DashboardsUnavailable)
from app.boxes.db.api import ConnectionProvider
from app.boxes.discovery.api import DiscoveryAPI
from app.boxes.identity.api import IdentityAPI

CONTRACT_VERSION = "3.0.0"   # 3.0.0: estate counts and node kinds are the connector role labels (building | floor | room | device | other); needs_review, classification, multi_building, kind_source, proposal_state, proposal_current, classification_current removed; node items gain safety_confirmed (MAJOR). 2.3.0: estate_tree, the merged tree of one building (MINOR, additive). 2.2.0: estate node items gain proposal_state; a caller who does not hold every building sees only sources Discovery confirms single-building (MINOR). 2.1.0: estate_overview / estate_nodes, read from the Discovery public API (MINOR, additive, step 4.10);
#                              2.0.0: an empty site answers ``window: None`` + empty payloads instead of DashboardsNoData (MAJOR, step 4.5);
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

    def estate_overview(self, sources: Sequence[tuple[str, str]], *, all_buildings: bool = False) -> dict:
        """What Discovery found, per source: ``sources`` = (source_code, building_code) pairs the CALLER has already scoped (this box applies no
        user scope and reads no Ingestion). At most 50 sources, by code (``truncated`` says more exist). Per source: ``healthy`` (Discovery
        ``source_health``, the one rule), discovery state, run summary, counts from Discovery only (by connector role label; null when it never ran),
        ``readings: "not_linked"`` (no link to Core telemetry yet). A multi-building source is left out unless ``all_buildings``. No sources =
        ``state: "no_sources"``, an empty list. Raises DiscoveryError (404 SOURCE_NOT_FOUND, 503)."""

    def estate_tree(self, sources: Sequence[str], *, all_buildings: bool = False) -> dict:
        """One building's merged tree: ``sources`` = the source codes of ONE building the CALLER has already scoped. Discovery
        ``site_tree`` plus {state: ok | no_sources, truncated (more than 50 sources)} and ``healthy`` per source. Without
        ``all_buildings`` only sources confirmed single-building are merged, silently. Raises DiscoveryError (503)."""

    def estate_nodes(self, source: str, kind: str | None = None, limit: int = 200, offset: int = 0, *, all_buildings: bool = False) -> dict:
        """A flat page of the newest physical tree of one source, by external_id: ``kind`` (building | floor | room | device | other: the
        connector's role label, unlabelled = other), ``name`` as UNTRUSTED vendor text, parent id, gap marks incl. ``lists_no_points``,
        ``status`` (missing nodes stay), ``safety`` (the connector's flag, null when unlabelled) and ``safety_confirmed`` (a person checked
        it; false when unknown); never the vendor path. ``limit`` 1..1000, ``offset`` >= 0, whole tree up to 50,000 nodes read then sliced.
        A source that never ran: ``state: "no_discovery"``, no items, ``healthy`` false. A multi-building source for a caller without
        ``all_buildings`` is the same 404 as an unknown source. Raises DashboardsInvalid, DiscoveryError (404 SOURCE_NOT_FOUND, 503)."""

    def health(self) -> dict:
        """Plain data, never raises: {"box": "dashboards", "status", "contract_version", "checks"}."""


def dashboards_box(db: ConnectionProvider, analytics: AnalyticsAPI, identity: IdentityAPI, discovery: DiscoveryAPI) -> DashboardsAPI:
    """The real implementation over the operational connections (health only), the Analytics box (equipment health), the Identity
    box (the filter options narrowed to the caller's scope) and the Discovery box (the estate view)."""
    from app.boxes.dashboards.impl.box import DashboardsImpl   # lazy: impl imports the types above
    return DashboardsImpl(db, analytics, identity, discovery, CONTRACT_VERSION)
