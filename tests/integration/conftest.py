"""Stop the whole integration run, loudly, unless PGHOST/PGPORT name a disposable DB (R3-15).

Done in pytest_configure (not at import) so pytest.exit(returncode=2) is honoured; it runs before
any test module is collected, so nothing imports or connects.
"""
import pytest

from pg_guard import disposable_pg_target


def pytest_configure(config):
    try:
        disposable_pg_target()
    except RuntimeError as exc:
        pytest.exit(str(exc), returncode=2)
