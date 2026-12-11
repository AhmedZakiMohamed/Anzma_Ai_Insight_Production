"""Public contract of the DB box, slice 1: connections only (docs/BLACK_BOX_ARCHITECTURE.md section 2.2).

The only module other code may import. Both drivers (psycopg2, psycopg v3) stay behind ``impl/``.
The SQL still lives in ``app/services/database_api.py`` and friends until step 20.
"""
from __future__ import annotations

from typing import Any, ContextManager, Protocol

from app.boxes.config.api import DbSettings
from app.boxes.db.errors import DbError, DbUnavailable  # noqa: F401  (re-exported)
from app.boxes.db.impl.event_map import EVENT_MAP  # noqa: F401  (re-exported: not part of the Protocol)
from app.boxes.db.impl.provider import OPERATIONAL_ERRORS, PgDatabase, json_param  # noqa: F401

CONTRACT_VERSION = "2.0.0"   # 2.0.0: health() returns plain data instead of BoxHealth (MAJOR, no consumer yet)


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


def get_alert(cur, alert_id):
    """TRANSITIONAL, not part of the Protocol (step 20): one stored alert in the API shape on the caller's cursor, or None
    (``db_adapter.get_alert``). Used by the Analytics box's chat reads (step 16) instead of a direct ``db_adapter`` import."""
    from app.adapters.database import db_adapter   # lazy: db_adapter imports this module
    return db_adapter.get_alert(cur, alert_id)


def db_box(settings: DbSettings) -> PgDatabase:
    """The real implementation, for the given DB settings section (it reads no environment itself)."""
    return PgDatabase(settings, CONTRACT_VERSION)
