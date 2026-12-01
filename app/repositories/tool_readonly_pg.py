"""Read-only PostgreSQL cursor factory for the analytics tools and their evidence check (Task 4).

``readonly_cursor()`` is the ``cursor_factory`` the three tool builders expect: a context manager that yields a
dict-row cursor inside a READ ONLY transaction, with a statement timeout (the offline-frequency design note asks for
one). Unlike ``dashboard_core_pg.open_readonly`` ("read-only-style"), the session here really is read-only, which is
also what ``validate_envelope_evidence`` requires before it resolves any reference.

Connection settings come from the same ``PG*`` variables as the rest of the application. ``psycopg`` is imported when a
cursor is opened, so importing this module (and the tool wiring that references it) needs no database driver.
"""
from __future__ import annotations

import os
from contextlib import contextmanager
from typing import Iterator

DEFAULT_STATEMENT_TIMEOUT_MS = 15_000


@contextmanager
def readonly_cursor(statement_timeout_ms: int = DEFAULT_STATEMENT_TIMEOUT_MS) -> Iterator[object]:
    import psycopg
    from psycopg.rows import dict_row

    timeout = int(statement_timeout_ms)
    if timeout < 1:
        raise ValueError("statement_timeout_ms must be positive")
    conninfo = {
        "host": os.getenv("PGHOST", "localhost"), "port": os.getenv("PGPORT", "5432"),
        "dbname": os.getenv("PGDATABASE", "anzma"), "user": os.getenv("PGUSER", "postgres"),
    }
    if os.getenv("PGPASSWORD"):
        conninfo["password"] = os.environ["PGPASSWORD"]
    conn = psycopg.connect(**conninfo, row_factory=dict_row, options=f"-c statement_timeout={timeout}")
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


def default_readonly_cursor_factory():
    """The production ``cursor_factory`` (a zero-argument callable returning the context manager)."""
    return readonly_cursor
