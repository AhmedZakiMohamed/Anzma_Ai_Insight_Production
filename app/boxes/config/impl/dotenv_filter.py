"""``.env`` loading with one guarded key. Same semantics as ``load_dotenv()`` (variables already in the process
environment win; ``${VAR}`` interpolation as before) except that a ``.env`` file can never switch authentication off."""
from __future__ import annotations

import logging
import os
from typing import MutableMapping

from dotenv import dotenv_values, find_dotenv

logger = logging.getLogger("anzma.config")
# Owner decision 2026-12-09: auth can be turned off only by the real process environment, never by a file that may be
# copied between machines. Compared case-insensitively because Windows environment names are.
GUARDED_KEYS = frozenset({"ANZMA_AUTH_DISABLED"})
# Owner decision 2026-12-10 (G-53): "local" relaxes the PGPASSWORD and security checks, so a .env file may not set it
# either. Other values (development, production) from a file stay allowed: they only make things stricter.
_LOCAL_ONLY_KEYS = frozenset({"ANZMA_ENVIRONMENT"})
_process_loaded = False


def load_dotenv_file(path: str | None = None, environ: MutableMapping[str, str] | None = None,
                     log: logging.Logger | None = None) -> list[str]:
    """Apply ``path`` (default: the nearest ``.env`` above this file) to ``environ`` (default: the process
    environment). Returns the guarded keys that were ignored; each is logged as a warning, without its value."""
    target = os.environ if environ is None else environ
    sink = logger if log is None else log
    path = find_dotenv() if path is None else path
    if not path:
        return []
    ignored = []
    for key, value in dotenv_values(path).items():
        name = key.strip().upper()
        if name in GUARDED_KEYS or (name in _LOCAL_ONLY_KEYS and (value or "").strip().lower() == "local"):
            ignored.append(key)
            sink.warning("Ignored %s in the .env file: authentication can only be switched off and the "
                         "environment set to local in the process environment, never from a .env file.", key)
        elif value is not None and key not in target:
            target[key] = value
    return ignored


def load_process_dotenv() -> list[str]:
    """Load the ``.env`` file into ``os.environ`` once per process (main.py and the dashboard repository both ask)."""
    global _process_loaded
    if _process_loaded:
        return []
    _process_loaded = True
    return load_dotenv_file()
