"""Connection opening and the unavailable-database guard of the DB box (moved from ``db_adapter``, step 20 slice 3).
Every impl module opens its connection here, so one patch point (``connection.connect``) covers all of them."""
from __future__ import annotations

import dataclasses
import functools
import logging

from app.boxes.config.api import config_box
from app.boxes.db.errors import DbUnavailable
from app.boxes.db.impl.provider import OPERATIONAL_ERRORS, PgDatabase

logger = logging.getLogger("anzma.db")


def connect(connect_timeout=5, **overrides):
    """Dict-row connection on the selected driver, from the PG* settings read now. ``overrides`` replace single
    DbSettings fields (host, port, dbname, user, password), as the scripts pass them. Raises DbUnavailable."""
    return PgDatabase(dataclasses.replace(config_box().db(), **overrides)).connection(connect_timeout=connect_timeout)


def guard(fn):
    """Turn a lost/unreachable database inside fn into DbUnavailable (a controlled error, not a crash). Driver text never
    goes into the exception message (G-17); only the exception type name is logged."""
    @functools.wraps(fn)
    def wrapper(*a, **kw):
        try:
            return fn(*a, **kw)
        except OPERATIONAL_ERRORS as exc:
            logger.warning("database unavailable: %s", type(exc).__name__)
            raise DbUnavailable() from exc
    return wrapper
