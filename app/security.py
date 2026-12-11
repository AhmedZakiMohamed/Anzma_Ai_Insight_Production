"""CORS helpers for the app shell (moved out of the old security module in step 11; the authentication half is the Identity box,
app/boxes/identity/impl/security.py). Doc section 8 puts these in Config/shell: step 22."""

from __future__ import annotations

import logging
from fastapi.middleware.cors import CORSMiddleware

from app.boxes.config.api import config_box


def cors_origins_from_env(environ=None, log: logging.Logger | None = None) -> list[str]:
    """Return exact valid HTTP(S) origins; invalid entries are ignored with a warning (the reader lives in the Config box)."""
    return list(config_box().cors_origins(environ, log))


def configure_cors(app, origins: list[str]) -> None:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )


def socketio_cors_origins(origins: list[str]):
    """Engine.IO None means same-origin validation; explicit lists are exact allowlists."""
    return origins if origins else None
