"""Public contract of the DB box, slice 1: connections only (docs/BLACK_BOX_ARCHITECTURE.md section 2.2).

The only module other code may import. Both drivers (psycopg2, psycopg v3) stay behind ``impl/``.
The SQL still lives in ``app/services/database_api.py`` and friends until step 20.
"""
from __future__ import annotations

from typing import Any, ContextManager, Protocol

from app.boxes.config.api import DbSettings
from app.boxes.db.errors import DbError, DbUnavailable  # noqa: F401  (re-exported)
from app.boxes.db.impl.event_map import EVENT_MAP  # noqa: F401  (re-exported: not part of the Protocol)
from app.boxes.db.impl.provider import OPERATIONAL_ERRORS, PgDatabase, json_param, store_alerts_legacy  # noqa: F401

CONTRACT_VERSION = "2.2.0"   # 2.2.0: connect() forwarder for the shell, security and the ops scripts (MINOR). 2.1.0: repository-style cursor functions for the Alerts box (MINOR). 2.0.0: health() returns plain data instead of BoxHealth (MAJOR, no consumer yet)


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


# TRANSITIONAL cursor functions (step 20), not part of the Protocol: they run on the caller's cursor, never commit, and
# return plain data. Alerts reaches the unified-schema SQL only through these. They forward to db_adapter, which imports
# this module, so the import is lazy. Same SQL, same parameters as before.
def _da():
    from app.adapters.database import db_adapter
    return db_adapter


def connect(connect_timeout=5, **overrides):
    """Dict-row connection from the PG* settings read now; ``overrides`` replace single DbSettings fields (host, port,
    dbname, user, password). Raises DbUnavailable (``db_adapter.connect``; looked up per call, so tests can patch either)."""
    return _da().connect(connect_timeout, **overrides)


Json = json_param   # JSONB parameter for the cursor's driver (same name db_adapter exposed)


def guard(fn):
    """Turn a lost/unreachable database inside fn into DbUnavailable (``db_adapter.guard``)."""
    return _da().guard(fn)


def enum_to_db(v):
    """Engine/API enum text -> the lowercase text stored in the database."""
    return _da().enum_to_db(v)


def load_context(cur, end, history_days=7):
    """Telemetry + event rows up to ``end`` as the event dicts the alert rules read (``db_adapter.load_context``)."""
    return _da().load_context(cur, end, history_days)


def latest_ts(cur):
    """Newest telemetry/event timestamp, or None (``db_adapter.latest_ts``)."""
    return _da().latest_ts(cur)


def store_alerts(cur, alerts):
    """Insert alerts not stored yet; returns the new alert ids (``db_adapter.store_alerts``, ON CONFLICT DO NOTHING)."""
    return _da().store_alerts(cur, alerts)


def get_asset(cur, asset_id):
    """One asset {id, name, system_type, location_id, zone} or None (``db_adapter.get_asset``)."""
    return _da().get_asset(cur, asset_id)


def get_alert(cur, alert_id):
    """One stored alert in the API shape on the caller's cursor, or None (``db_adapter.get_alert``). Used by the Analytics
    box's chat reads (step 16) and the Alerts box."""
    return _da().get_alert(cur, alert_id)


def save_explanation(cur, alert_id, response):
    """Store the explanation contract response; False when ai_source is not storable (``db_adapter.save_explanation``)."""
    return _da().save_explanation(cur, alert_id, response)


def asset_status_rows(conn, start, end):
    """Current dashboard status per asset for the window, on a psycopg v3 style connection (``dashboard_core_pg``)."""
    from app.repositories.dashboard_core_pg import asset_status_rows as rows   # lazy: that module imports this one
    return rows(conn, start, end)


def db_box(settings: DbSettings) -> PgDatabase:
    """The real implementation, for the given DB settings section (it reads no environment itself)."""
    return PgDatabase(settings, CONTRACT_VERSION)
