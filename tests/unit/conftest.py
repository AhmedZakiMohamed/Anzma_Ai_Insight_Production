"""Unit tests never talk to a real database: any real driver connect fails at once (incident 2026-12-09).
Tests that need a connection patch `connect` with a fake, which overrides this block."""
import psycopg
import psycopg2


def _blocked(*args, **kwargs):
    raise RuntimeError("Unit tests must not connect to a real database (tests/unit/conftest.py). Use a fake.")


psycopg.connect = _blocked
psycopg2.connect = _blocked
