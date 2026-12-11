"""The one place that imports psycopg / psycopg2 and opens connections (R3-14). Settings arrive in the constructor."""
from __future__ import annotations

import logging
from contextlib import contextmanager
from time import perf_counter
from typing import Iterator

from app.boxes.config.api import DbSettings, MissingSecret
from app.boxes.db.errors import DbUnavailable

logger = logging.getLogger("anzma.db")

# psycopg2 or psycopg (v3), whichever is installed
_DRIVERS: dict = {}
for _name in ("psycopg2", "psycopg"):
    try:
        _DRIVERS[_name] = __import__(_name)
    except ImportError:
        pass
if not _DRIVERS:
    raise ImportError("install psycopg2-binary or psycopg[binary]")

# every "database is not reachable / connection is gone" error of every installed driver
OPERATIONAL_ERRORS = tuple(c for m in _DRIVERS.values() for c in (m.OperationalError, m.InterfaceError))


def json_param(cur, obj):
    """JSONB parameter for the driver that owns this cursor."""
    if type(cur).__module__.startswith("psycopg2"):
        from psycopg2.extras import Json as J
        return J(obj)
    from psycopg.types.json import Jsonb
    return Jsonb(obj)


def store_alerts_legacy(cur, alerts, start, end):
    """Old alert_engine.store_alerts, moved unchanged (psycopg2 Json/execute_values; no caller today). Not committed here."""
    from psycopg2.extras import Json, execute_values   # lazy: psycopg (v3) only installations never call this
    cur.execute("DELETE FROM alerts WHERE first_ts > %s AND first_ts <= %s", (start, end))
    if alerts:
        execute_values(cur, """INSERT INTO alerts
            (rule_id, detection_method, severity, asset_id, title, summary, first_ts, last_ts, detected_ts, evidence)
            VALUES %s""",
                       [(a["rule_id"], a["detection_method"], a["severity"], a["asset_id"], a["title"], a["summary"],
                         a["first_ts"], a["last_ts"], a["detected_ts"], Json(a["evidence"])) for a in alerts])
    return len(alerts)


class PgDatabase:
    def __init__(self, settings: DbSettings, contract_version: str = ""):
        self._s = settings
        self._version = contract_version
        # psycopg2 first, then psycopg; ANZMA_DRIVER forces one if installed
        self.driver = settings.driver if settings.driver in _DRIVERS else next(iter(_DRIVERS))

    def require_password(self) -> bool:
        """G-42, one check for every connection path. An unset or blank PGPASSWORD raises MissingSecret before any
        connect unless ANZMA_ENVIRONMENT=local (then it warns on anzma.db). Returns True when a password is set."""
        if (self._s.password or "").strip():
            return True
        if self._s.environment != "local":
            raise MissingSecret("PGPASSWORD is not set; it is required unless ANZMA_ENVIRONMENT=local.")
        logger.warning("PGPASSWORD is not set; connecting without a password (ANZMA_ENVIRONMENT=local only).")
        return False

    def connection(self, *, connect_timeout: int = 5):
        self.require_password()
        try:
            if self.driver == "psycopg2":
                import psycopg2.extras
                return _DRIVERS["psycopg2"].connect("", cursor_factory=psycopg2.extras.RealDictCursor,
                                                    connect_timeout=connect_timeout, **self._s.connect_kwargs())
            from psycopg.rows import dict_row
            return _DRIVERS["psycopg"].connect("", row_factory=dict_row, connect_timeout=connect_timeout,
                                               **self._s.connect_kwargs())
        except OPERATIONAL_ERRORS as exc:
            logger.warning("database unavailable: %s", type(exc).__name__)  # driver text can carry credentials
            raise DbUnavailable() from exc

    def _connect_v3(self, **kwargs):
        """psycopg v3 connect; a driver error becomes DbUnavailable (the raw text carries host, user and database)."""
        try:
            return self._v3().connect(**kwargs)
        except OPERATIONAL_ERRORS as exc:
            logger.warning("database unavailable: %s", type(exc).__name__)
            raise DbUnavailable() from exc

    def _v3(self):
        if "psycopg" not in _DRIVERS:
            raise ImportError("psycopg (v3) is required")
        return _DRIVERS["psycopg"]

    def dashboard_connection(self):
        """As dashboard_core_pg.open_readonly did, but an unset PGPASSWORD no longer becomes 'change-me' (G-42): outside
        ANZMA_ENVIRONMENT=local it raises MissingSecret before any connect; in local it warns and sends no password.
        Connect errors -> DbUnavailable."""
        from psycopg.rows import dict_row
        s = self._s
        conninfo = {"host": s.host, "port": s.port, "dbname": s.dbname, "user": s.user}
        if self.require_password():
            conninfo["password"] = s.password
        conn = self._connect_v3(**conninfo, row_factory=dict_row)
        conn.execute("SET TIME ZONE 'UTC'")
        return conn

    @contextmanager
    def readonly_cursor(self, statement_timeout_ms: int = 15_000) -> Iterator[object]:
        """As tool_readonly_pg.readonly_cursor did (password only when set); connect errors -> DbUnavailable."""
        from psycopg.rows import dict_row
        timeout = int(statement_timeout_ms)
        if timeout < 1:
            raise ValueError("statement_timeout_ms must be positive")
        s = self._s
        conninfo = {"host": s.host, "port": s.port, "dbname": s.dbname, "user": s.user}
        if self.require_password():
            conninfo["password"] = s.password
        conn = self._connect_v3(**conninfo, row_factory=dict_row, options=f"-c statement_timeout={timeout}")
        try:
            conn.read_only = True                    # must precede the first statement of the transaction
            conn.execute("SET TIME ZONE 'UTC'")
            with conn.cursor() as cur:
                yield cur
        finally:
            try:
                conn.rollback()
            finally:
                conn.close()

    def health(self) -> dict:
        """Never raises; plain data (the shell turns it into its BoxHealth); the message names the failure type only."""
        start = perf_counter()
        try:
            conn = self.connection(connect_timeout=2)
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT 1")
                    cur.fetchone()
            finally:
                conn.close()
            check = {"name": "connect", "ok": True, "latency_ms": round((perf_counter() - start) * 1000, 1),
                     "message": "reachable"}
        except Exception as exc:
            check = {"name": "connect", "ok": False, "latency_ms": None, "message": type(exc).__name__}
        return {"box": "db", "status": "ok" if check["ok"] else "down", "contract_version": self._version,
                "checks": [check]}
