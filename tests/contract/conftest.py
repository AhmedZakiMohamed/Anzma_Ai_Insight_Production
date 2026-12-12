"""Contract tests never talk to a real database or model: any real driver connect or urllib request fails at once (same
DB block as tests/unit/conftest.py). Tests that need one patch `connect` / `urlopen` with a fake (monkeypatch), which
overrides this."""
import urllib.request

import psycopg
import psycopg2
import pytest


def _blocked(*args, **kwargs):
    raise RuntimeError("Contract tests must not connect to a real database (tests/contract/conftest.py). Use a fake.")


def _no_network(*args, **kwargs):
    raise RuntimeError("Contract tests must not make network calls (tests/contract/conftest.py). Stub the transport.")


psycopg.connect = _blocked
psycopg2.connect = _blocked


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Only for tests under tests/contract (unit tests in the same session keep their own urlopen patches)."""
    monkeypatch.setattr(urllib.request, "urlopen", _no_network)
