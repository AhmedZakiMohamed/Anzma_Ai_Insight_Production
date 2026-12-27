"""Chat characterisation fixtures (work order 2026-12-08 step 5). Tests only; no product code is touched.

* Runs only inside the isolated runner (scripts/test/run_integration.sh) with ANZMA_CHARACTERISATION_TESTS=1;
  anywhere else every test in this folder is skipped before any database is touched.
* Each test module gets its own fresh database, so chat goldens never depend on, or change, the data other
  characterisation tests see. The seed's now() anchor is pinned, so values and timestamps repeat on every run.
* No real model call: OllamaProvider.complete is replaced by the fake for the whole session, and OLLAMA_HOST points
  at an unroutable address in case anything bypasses the patch.
* Goldens: golden/<name>.json. Set ANZMA_GOLDEN_OUT=<dir> to write them there instead of comparing.
"""
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import pytest

os.environ["OLLAMA_HOST"] = "http://192.0.2.1:9"   # TEST-NET-1, unroutable; only matters if app.main is not imported yet
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "integration"))
import pg_guard  # noqa: E402  single owner of the disposable-database rule

RUNNER = os.getenv("ANZMA_CHARACTERISATION_TESTS") == "1" and pg_guard.is_isolated_runner(os.environ)


def pytest_collection_modifyitems(config, items):
    if RUNNER:
        return
    skip = pytest.mark.skip(reason="chat characterisation runs only in the isolated runner (scripts/test/run_integration.sh)")
    for item in items:
        if HERE in Path(str(item.fspath)).resolve().parents:
            item.add_marker(skip)


@pytest.fixture(scope="session", autouse=True)
def no_real_model():
    """Every OllamaProvider instance (app.main.container.model, ai_explainer) answers from the fake."""
    from app.boxes.model.impl.ollama import OllamaProvider
    from chat_support import FAKE
    original = OllamaProvider.complete
    OllamaProvider.complete = lambda self, **kw: FAKE.complete(**kw)
    yield FAKE
    OllamaProvider.complete = original


# Chat words time windows and data age against the current time; a fixed clock keeps the goldens the same on any day.
# The seeded data is dated early November, so it is old at this instant, as it is in the deployment.
CHAT_NOW = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)


class _ChatClock(datetime):
    @classmethod
    def now(cls, tz=None):
        return CHAT_NOW.astimezone(tz or timezone.utc)


@pytest.fixture(autouse=True)
def chat_clock(monkeypatch):
    from app.boxes.analytics.impl import chat_reads
    from app.boxes.chat.impl import freshness
    monkeypatch.setattr(chat_reads, "datetime", _ChatClock)
    monkeypatch.setattr(freshness, "now", lambda: CHAT_NOW)


@pytest.fixture
def fake_model():
    from chat_support import FAKE
    FAKE.calls.clear()
    FAKE.router_replies.clear()
    yield FAKE
    FAKE.router_replies.clear()


@pytest.fixture(scope="module")
def chat_env():
    """Fresh database for this module; PGDATABASE points at it only while the module runs."""
    import psycopg
    from psycopg.rows import dict_row
    from chat_support import ChatEnv, build_database, seed_users
    host, port = pg_guard.disposable_pg_target()
    user, password = os.environ.get("PGUSER", "postgres"), os.environ["PGPASSWORD"]
    name = f"anzma_char_chat_{uuid4().hex[:10]}"
    admin = psycopg.connect(host=host, port=port, dbname="postgres", user=user, password=password, autocommit=True)
    admin.execute(f'CREATE DATABASE "{name}"')
    db = psycopg.connect(host=host, port=port, dbname=name, user=user, password=password, autocommit=True,
                         row_factory=dict_row)
    previous = os.environ.get("PGDATABASE")
    try:
        build_database(db, name)
        tokens = seed_users(db)
        os.environ["PGDATABASE"] = name
        yield ChatEnv(db, tokens)
    finally:
        if previous is None:
            os.environ.pop("PGDATABASE", None)
        else:
            os.environ["PGDATABASE"] = previous
        db.close()
        admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        admin.close()
