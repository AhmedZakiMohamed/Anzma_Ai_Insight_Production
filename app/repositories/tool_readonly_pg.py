"""Read-only PostgreSQL cursor factory for the analytics tools and their evidence check (Task 4).

``readonly_cursor()`` is the ``cursor_factory`` the three tool builders expect: a context manager that yields a
dict-row cursor inside a READ ONLY transaction, with a statement timeout (the offline-frequency design note asks for
one). Unlike ``dashboard_core_pg.open_readonly`` ("read-only-style"), the session here really is read-only, which is
also what ``validate_envelope_evidence`` requires before it resolves any reference.

Connection settings come from the same ``PG*`` variables as the rest of the application. The driver is
imported by the DB box.
"""
from __future__ import annotations

from typing import ContextManager

from app.boxes.config.api import load_db_settings
from app.boxes.db.api import db_box

DEFAULT_STATEMENT_TIMEOUT_MS = 15_000


def readonly_cursor(statement_timeout_ms: int = DEFAULT_STATEMENT_TIMEOUT_MS) -> ContextManager[object]:
    """The cursor itself now lives in the DB box (app/boxes/db/impl); settings are read at call time."""
    return db_box(load_db_settings()).readonly_cursor(statement_timeout_ms)


def default_readonly_cursor_factory():
    """The production ``cursor_factory`` (a zero-argument callable returning the context manager)."""
    return readonly_cursor
