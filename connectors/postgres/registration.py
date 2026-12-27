"""Registers the PostgreSQL adapter with the universal runtime. No sync job: it lists assets and reads no telemetry.

Settings: ``host``, ``database`` and ``user`` (required); ``port`` (5432), ``tls`` (default true: certificate and host name verified,
optional ``ca_file``; ``tls=false`` also needs ``allow_cleartext=true`` and a non-public address), ``timeout_seconds`` (connect, 10).
The ``password`` is a secret reference. See README.md for the two views.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Mapping

from connectors.runtime.registry import AdapterRegistration

from .connector import PostgresConfig, PostgresConnector

OPTIONAL = ("port", "tls", "allow_cleartext", "ca_file", "timeout_seconds")


def registration(connect_factory: Callable[..., Any] | None = None) -> AdapterRegistration:
    """``connect_factory`` lets a test supply a fake connection; production uses ``psycopg.connect``."""
    def build(settings: Mapping[str, Any], secrets: Mapping[str, str]) -> PostgresConnector:
        return PostgresConnector(PostgresConfig.from_settings(settings), secrets["password"], connect_factory)

    return AdapterRegistration.from_files(Path(__file__).parent, build=build, optional_settings=OPTIONAL,
                                          validate_settings=PostgresConfig.from_settings)
