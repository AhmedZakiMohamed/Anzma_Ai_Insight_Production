"""Public contract of the DB box (docs/BLACK_BOX_ARCHITECTURE.md section 2.2).

The only module other code may import. Both drivers (psycopg2, psycopg v3) stay behind ``impl/``.
The dashboard KPI, stored-alert and freshness SQL lives in ``impl/stored_reads.py`` and ``impl/dashboard_core.py`` (step 20 slice 3).
"""
from __future__ import annotations

from typing import Any, ContextManager, Protocol

from app.boxes.config.api import DbSettings
from app.boxes.db.errors import DbError, DbUnavailable  # noqa: F401  (re-exported)
from app.boxes.db.impl import connection as _connection
from app.boxes.db.impl.alert_rows import (  # noqa: F401  (re-exported: cursor functions of the Alerts/Analytics boxes)
    enum_to_db, get_alert, get_asset, latest_ts, load_context, save_explanation, store_alerts)
from app.boxes.db.impl.connection import guard  # noqa: F401  (a lost/unreachable database -> DbUnavailable)
from app.boxes.db.impl.event_map import EVENT_MAP  # noqa: F401  (re-exported: not part of the Protocol)
from app.boxes.db.impl.provider import OPERATIONAL_ERRORS, PgDatabase, json_param  # noqa: F401
from app.boxes.db.impl.dashboard_core import (  # noqa: F401  (re-exported: the cursor-style KPI core, step 20 slice 3)
    asset_status_rows, format_ts, get_dashboard_summary as core_dashboard_summary, open_readonly)
from app.boxes.db.impl.equipment_health import EquipmentHealthData  # noqa: F401
from app.boxes.db.impl.stored_reads import (  # noqa: F401  (re-exported: dashboard KPI, stored-alert and freshness reads)
    DashboardError, NoDataError, check_ready, get_alert_detail, get_alert_page, get_alert_scope_map, get_alerts_after,
    get_building_codes, get_building_id, get_data_gap_page, get_dashboard_filter_options, get_dashboard_overview,
    get_dashboard_summary, get_dashboard_trends, get_equipment_health_data, get_freshness_page, get_latest_alert_cursor,
    get_source_liveness_page)

CONTRACT_VERSION = "3.0.0"   # 3.0.0: store_alerts_legacy removed (step 21, G-138; MAJOR: a public name that 2.1.0 added; no caller). 2.3.0: the dashboard KPI, stored-alert/freshness and cursor SQL lives in impl/ (step 20 slice 3); new names, none removed (MINOR). 2.2.0: connect() forwarder for the shell, security and the ops scripts (MINOR). 2.1.0: repository-style cursor functions for the Alerts box (MINOR). 2.0.0: health() returns plain data instead of BoxHealth (MAJOR, no consumer yet)


class DbAPI(Protocol):
    """Stable part of the contract (slice 1: only health; the ADB read/write API arrives with step 20)."""

    def health(self) -> dict:
        """Plain data like the Config box: {"box", "status", "contract_version", "checks": [{name, ok, latency_ms, message}]}."""


class ConnectionProvider(Protocol):
    """TRANSITIONAL (A_DB_Session), not under CONTRACT_VERSION: deleted in step 20 when the SQL moves behind ADB."""

    def connection(self, *, connect_timeout: int = 5) -> Any:
        """Dict-row connection on the selected driver (psycopg2 first, ANZMA_DRIVER forces one). Raises DbUnavailable."""

    def readonly_cursor(self, statement_timeout_ms: int = 15_000) -> ContextManager[Any]:
        """Dict-row cursor in a READ ONLY transaction with a statement timeout (psycopg v3); rolled back on exit."""

    def dashboard_connection(self) -> Any:
        """psycopg v3 dict-row connection, session in UTC, not read-only (what dashboard_core_pg.open_readonly returned)."""


# Cursor functions (step 20): they run on the caller's cursor, never commit, and return plain data. Same SQL, same
# parameters as the old ``db_adapter``; the code is in ``impl/alert_rows.py`` and ``impl/connection.py``.

Json = json_param   # JSONB parameter for the cursor's driver


def connect(connect_timeout=5, **overrides):
    """Dict-row connection from the PG* settings read now; ``overrides`` replace single DbSettings fields (host, port,
    dbname, user, password). Raises DbUnavailable. Looked up per call, so tests patch ``impl.connection.connect`` once."""
    return _connection.connect(connect_timeout, **overrides)


def db_box(settings: DbSettings) -> PgDatabase:
    """The real implementation, for the given DB settings section (it reads no environment itself)."""
    return PgDatabase(settings, CONTRACT_VERSION)
