"""Contract tests never talk to a real database: any real driver connect fails at once (same block as
tests/unit/conftest.py). Tests that need a connection patch `connect` with a fake (monkeypatch), which overrides this."""
import psycopg
import psycopg2


def _blocked(*args, **kwargs):
    raise RuntimeError("Contract tests must not connect to a real database (tests/contract/conftest.py). Use a fake.")


psycopg.connect = _blocked
psycopg2.connect = _blocked
