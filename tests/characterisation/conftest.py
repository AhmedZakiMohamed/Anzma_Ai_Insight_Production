"""Fixtures of the characterisation suite: a seeded disposable database and an app client with auth ON.

Shared by tests/characterisation/routes (step 4) and tests/characterisation/chat (step 5). The database tests run only
when the runner (scripts/test/in_container.sh, group H) or a developer with a disposable PostgreSQL on a 18000-19999
host port sets ANZMA_CHARACTERISATION_TESTS=1 and PGDATABASE=anzma_char_it; otherwise they skip.
"""
from __future__ import annotations

import hashlib
import os
import secrets
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import char_helpers  # noqa: E402

os.environ["ANZMA_AUTH_DISABLED"] = "false"  # auth ON whatever a developer .env says (the app import happens after this)
os.environ.setdefault("ANZMA_API_TOKEN", secrets.token_hex(16))
os.environ.setdefault("ANZMA_INGEST_RATE_LIMIT_PER_MIN", "100000")
os.environ.setdefault("ANZMA_INGEST_RATE_LIMIT_BURST", "100000")

ADMIN_EMAIL = "char-admin@example.test"
RESTRICTED_EMAIL = "char-restricted@example.test"
LOGIN_EMAIL, LOGIN_PASSWORD = "char-login@example.test", "Char-login-password-1"
RESTRICTED_PERMISSIONS = ("dashboard.view", "dashboard.customize", "incidents.view", "incidents.ack", "alerts.view",
                          "equipment.view", "sources.view", "analytics.run")


class Ctx:
    """Seeded state plus a `call` helper. `ids` is what `char_helpers.normalise` maps to stable labels."""

    def __init__(self, db, app_module):
        self.db, self.app = db, app_module
        self.tokens: dict[str, str] = {}
        self.ids = {"user": {}, "role": {}}
        self.source_key = ""

    def q(self, sql, *params):
        row = self.db.execute(sql, params).fetchone()
        return row

    def call(self, user, method, url, **kwargs):
        """One request with a fresh client (no shared cookie jar). user: None, 'admin', 'restricted' or 'source'."""
        from fastapi.testclient import TestClient
        headers = dict(kwargs.pop("headers", None) or {})
        if user in self.tokens:
            headers["Authorization"] = f"Bearer {self.tokens[user]}"
        return TestClient(self.app.api).request(method, url, headers=headers, **kwargs)

    def snap(self, response):
        return char_helpers.snapshot(response, self.ids)


def _new_user(db, email, name, role_ids, password_hash=None):
    user_id = db.execute("""INSERT INTO users(email,display_name,password_hash,status)
                            VALUES (%s,%s,%s,'active') RETURNING user_id""", (email, name, password_hash)).fetchone()["user_id"]
    for role_id in role_ids:
        db.execute("INSERT INTO user_roles(user_id,role_id) VALUES (%s,%s)", (user_id, role_id))
    return user_id


def _session(db, user_id):
    token = secrets.token_urlsafe(32)
    db.execute("INSERT INTO user_sessions(user_id,token_hash,expires_at) VALUES (%s,%s,now()+interval '8 hours')",
               (user_id, hashlib.sha256(token.encode()).hexdigest()))
    return token


# The seed anchors its data on now(); pinning the anchor makes every value and timestamp repeat on every run
# (same pin as tests/characterisation/chat, so both folders describe the same seeded building).
PINNED_NOW = "TIMESTAMPTZ '2026-11-03 12:00:00+00'"
PRE_013 = ["003_incidents", "004_chat_views", "005_alert_uniqueness", "006_ingestion_foundation",
           "007_event_source_identity", "008_ingestion_contract_conformance", "009_freshness_expectations",
           "010_data_gap_lifecycle", "011_source_liveness", "012_asset_state_shadow"]
ROOT = Path(__file__).resolve().parents[2]


def _build_database(db, name):
    """Schema, then the demo seed with the now() anchor pinned, then migrations 003-012, then the repo's own migration runner (013+)."""
    db.execute((ROOT / "db/init/anzma_schema.sql").read_text(encoding="utf-8"))
    seed = (ROOT / "db/init/anzma_demo_seed.sql").read_text(encoding="utf-8")
    assert "extract(epoch FROM now())" in seed, "seed anchor changed: re-check the pinned-anchor replacement"
    db.execute(seed.replace("extract(epoch FROM now())", f"extract(epoch FROM {PINNED_NOW})"))
    for migration in PRE_013:
        db.execute((ROOT / f"db/migrations/{migration}.sql").read_text(encoding="utf-8"))
    done = subprocess.run([sys.executable, str(ROOT / "scripts/apply_migrations.py"), "--yes", "--allow-host-target", name],
                          cwd=ROOT, env=dict(os.environ, PGDATABASE=name), capture_output=True, text=True)
    assert done.returncode == 0, done.stdout + done.stderr


@pytest.fixture(scope="session")
def ctx():
    reason = char_helpers.gate_reason()
    if reason:
        pytest.skip(reason)
    import psycopg
    from psycopg.rows import dict_row
    connect = dict(host=os.environ["PGHOST"], port=os.environ["PGPORT"], user=os.environ["PGUSER"],
                   password=os.environ["PGPASSWORD"], autocommit=True)
    name = f"anzma_char_routes_{secrets.token_hex(5)}"   # own database: other characterisation tests never see this data
    admin = psycopg.connect(dbname="postgres", **connect)
    admin.execute(f'CREATE DATABASE "{name}"')
    db = psycopg.connect(dbname=name, row_factory=dict_row, **connect)
    previous = os.environ["PGDATABASE"]
    try:
        _build_database(db, name)
        os.environ["PGDATABASE"] = name   # the app opens its connections from the environment
        yield from _seeded(db)
    finally:
        os.environ["PGDATABASE"] = previous
        db.close()
        admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        admin.close()


def _seeded(db):
    import app.main as app_module
    assert not app_module.container.identity.auth_disabled, "characterisation tests need auth ON"
    from app.boxes.identity.impl.passwords import hash_password
    c = Ctx(db, app_module)

    admin_role = c.q("SELECT role_id FROM roles WHERE name='Administrator'")["role_id"]
    operation_role = c.q("SELECT role_id FROM roles WHERE name='Operation'")["role_id"]
    main = c.q("SELECT building_id FROM buildings WHERE building_code='MAIN-TOWER'")["building_id"]
    annex = c.q("SELECT building_id FROM buildings WHERE building_code='DATA-CENTER-ANNEX'")["building_id"]
    restricted_role = db.execute("INSERT INTO roles(name,description) VALUES ('char-restricted','fixture') RETURNING role_id").fetchone()["role_id"]
    for code in RESTRICTED_PERMISSIONS:
        db.execute("INSERT INTO role_permissions(role_id,permission_code) VALUES (%s,%s)", (restricted_role, code))
    db.execute("INSERT INTO role_scopes(role_id,building_id,system_type_code) VALUES (%s,%s,'HVAC')", (restricted_role, annex))
    c.edit_role = db.execute("INSERT INTO roles(name,description) VALUES ('char-edit-role','fixture') RETURNING role_id").fetchone()["role_id"]
    c.drop_role = db.execute("INSERT INTO roles(name,description) VALUES ('char-drop-role','fixture') RETURNING role_id").fetchone()["role_id"]

    c.admin_id = _new_user(db, ADMIN_EMAIL, "Char Admin", [admin_role])
    c.restricted_id = _new_user(db, RESTRICTED_EMAIL, "Char Restricted", [restricted_role])
    c.victim_id = _new_user(db, "char-victim@example.test", "Char Victim", [operation_role])
    c.login_id = _new_user(db, LOGIN_EMAIL, "Char Login", [operation_role], hash_password(LOGIN_PASSWORD))
    c.tokens = {"admin": _session(db, c.admin_id), "restricted": _session(db, c.restricted_id)}
    c.ids["user"] = {c.admin_id: "<admin>", c.restricted_id: "<restricted>", c.victim_id: "<victim>", c.login_id: "<login>"}
    c.ids["role"] = {restricted_role: "<role restricted>", c.edit_role: "<role edit>", c.drop_role: "<role drop>"}
    c.restricted_role = restricted_role

    # An ingestion source with a key (as the repo's admin script and test_frontend_api do) for the /api/v1/ingest routes.
    c.source_code = "CHAR-SOURCE"
    db.execute("INSERT INTO data_sources(source_code,building_id,connector_name,connector_version) VALUES (%s,%s,'characterisation','1')",
               (c.source_code, main))
    c.source_key = f"azk_{secrets.token_hex(6)}_{secrets.token_urlsafe(32)}"
    db.execute("INSERT INTO source_credentials(source_id,key_prefix,key_hash) SELECT source_id,%s,%s FROM data_sources WHERE source_code=%s",
               (c.source_key.split("_")[1], hashlib.sha256(c.source_key.encode()).hexdigest(), c.source_code))
    c.tokens["source"] = c.source_key

    # Detect the seeded faults once so alert/incident routes have data (the /alerts/run golden records the repeat run).
    if c.q("SELECT count(*) AS n FROM alerts")["n"] == 0:
        first = c.call("admin", "POST", "/alerts/run")
        assert first.status_code == 200 and first.json()["new_alerts"] >= 8, first.text
    yield c
