"""One fail-closed PGPASSWORD rule for the operator scripts (G-103). A blank password is accepted only when
ANZMA_ENVIRONMENT=local; otherwise ``fail`` runs (default: exit with the message) before any connect."""
from __future__ import annotations

import os
import sys
from typing import Callable, Mapping

MESSAGE = "PGPASSWORD is not set; required unless ANZMA_ENVIRONMENT=local"


def pg_password(env: Mapping[str, str] | None = None, fail: Callable[[str], str] = sys.exit) -> str:
    env = os.environ if env is None else env
    return env.get("PGPASSWORD") or ("" if env.get("ANZMA_ENVIRONMENT") == "local" else fail(MESSAGE))
