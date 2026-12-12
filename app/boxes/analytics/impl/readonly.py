"""The production read-only cursor factory for the analytics tools and their evidence check (was
``app/repositories/tool_readonly_pg.py``): the cursor itself lives in the DB box (a READ ONLY transaction with a statement
timeout); the PG* settings are read at call time, as before."""
from __future__ import annotations

from typing import ContextManager

from app.boxes.config.api import config_box
from app.boxes.db.api import db_box

DEFAULT_STATEMENT_TIMEOUT_MS = 15_000


def readonly_cursor(statement_timeout_ms: int = DEFAULT_STATEMENT_TIMEOUT_MS) -> ContextManager[object]:
    return db_box(config_box().db()).readonly_cursor(statement_timeout_ms)


def default_readonly_cursor_factory():
    """The production ``cursor_factory`` (a zero-argument callable returning the context manager)."""
    return readonly_cursor
