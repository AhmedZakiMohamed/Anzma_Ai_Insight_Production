"""Fake DB box (ConnectionProvider + health) for tests of other boxes and for the contract test: no driver, no database."""
from __future__ import annotations

from contextlib import contextmanager

from app.boxes.db.errors import DbUnavailable

CONTRACT_VERSION = "2.1.0"


class FakeCursor:
    def __init__(self, rows=()):
        self.rows, self.executed = list(rows), []

    def execute(self, sql, params=None):
        self.executed.append((sql, params))

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return list(self.rows)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeConnection:
    def __init__(self, rows=()):
        self.cursor_obj, self.closed, self.rolled_back, self.read_only = FakeCursor(rows), False, False, False

    def cursor(self):
        return self.cursor_obj

    def execute(self, sql, params=None):
        self.cursor_obj.execute(sql, params)

    def rollback(self):
        self.rolled_back = True

    def commit(self):
        pass

    def close(self):
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeDb:
    """``down=True`` makes every connection attempt raise DbUnavailable, like the real box."""

    def __init__(self, down: bool = False, rows=()):
        self.down, self.rows, self.opened = down, rows, []

    def _open(self) -> FakeConnection:
        if self.down:
            raise DbUnavailable()
        conn = FakeConnection(self.rows)
        self.opened.append(conn)
        return conn

    def connection(self, *, connect_timeout: int = 5):
        return self._open()

    def dashboard_connection(self):
        return self._open()

    @contextmanager
    def readonly_cursor(self, statement_timeout_ms: int = 15_000):
        if int(statement_timeout_ms) < 1:
            raise ValueError("statement_timeout_ms must be positive")
        conn = self._open()
        conn.read_only = True
        try:
            yield conn.cursor()
        finally:
            conn.rollback()
            conn.close()

    def health(self) -> dict:
        return {"box": "db", "status": "down" if self.down else "ok", "contract_version": CONTRACT_VERSION,
                "checks": [{"name": "connect", "ok": not self.down, "latency_ms": None, "message": "fake"}]}
