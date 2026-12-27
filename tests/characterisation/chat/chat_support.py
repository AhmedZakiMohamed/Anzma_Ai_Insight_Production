"""Helpers for the chat characterisation tests (step 5): fake model, database build, users, golden files.

Imported by conftest.py (fixtures) and the test modules. Unique module name on purpose: a parent conftest.py
exists, so `from conftest import ...` would be ambiguous.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
from pathlib import Path

from app.boxes.model.api import ModelReply, ToolCall

ROOT = Path(__file__).resolve().parents[3]
GOLDEN = Path(__file__).resolve().parent / "golden"
PINNED_NOW = "TIMESTAMPTZ '2026-11-03 12:00:00+00'"
PRE_013 = ["003_incidents", "004_chat_views", "005_alert_uniqueness", "006_ingestion_foundation",
           "007_event_source_identity", "008_ingestion_contract_conformance", "009_freshness_expectations",
           "010_data_gap_lifecycle", "011_source_liveness", "012_asset_state_shadow"]
EXPLAIN_PROMPT = "You are an assistant for a building operations team"
ROUTER_PROMPT = "You route one operational question about a building"   # start of chat_tool_router.v2.txt


class FakeModelProvider:
    """ModelProvider with canned replies keyed on the prompt; records every call; never touches the network."""

    def __init__(self):
        self.calls: list[dict] = []
        self.router_replies: dict[str, ModelReply | Exception] = {}   # user text -> reply for the tool-router prompt

    def complete(self, *, messages, tools=None, response_format=None, options=None, keep_alive=None) -> ModelReply:
        system, user = messages[0]["content"], messages[-1]["content"]
        self.calls.append({"system": system[:60], "user": user, "tools": [t["name"] for t in tools or []],
                           "response_format": response_format})
        if system.startswith(EXPLAIN_PROMPT):
            return ModelReply(content=json.dumps({"summary": "The recorded evidence supports this alert [E1].",
                                                  "cause_ids": [], "action_ids": [], "evidence_refs": ["E1"],
                                                  "confidence": "low"}), prompt_tokens=1)
        if system.startswith(ROUTER_PROMPT):
            reply = self.router_replies.get(user, ModelReply(content=""))
            if isinstance(reply, Exception):
                raise reply
            return reply
        raise AssertionError(f"unexpected prompt sent to the model: {system[:80]!r}")


FAKE = FakeModelProvider()


def tool_reply(name, **arguments):
    return ModelReply(tool_calls=(ToolCall(name=name, arguments=arguments),))


def build_database(db, name):
    """Schema, then the demo seed with the now() anchor pinned, 003-012, then the real migration runner, then chat events."""
    db.execute((ROOT / "db/init/anzma_schema.sql").read_text(encoding="utf-8"))
    seed = (ROOT / "db/init/anzma_demo_seed.sql").read_text(encoding="utf-8")
    assert "extract(epoch FROM now())" in seed, "seed anchor changed: re-check the pinned-anchor replacement"
    db.execute(seed.replace("extract(epoch FROM now())", f"extract(epoch FROM {PINNED_NOW})"))
    for migration in PRE_013:
        db.execute((ROOT / f"db/migrations/{migration}.sql").read_text(encoding="utf-8"))
    result = subprocess.run([sys.executable, str(ROOT / "scripts/apply_migrations.py"), "--yes"], cwd=ROOT,
                            env=dict(os.environ, PGDATABASE=name), capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    _seed_events(db)


def _seed_events(db):
    """One source in MAIN-TOWER with two doors and two cameras, and source-identified door/offline events."""
    q = lambda sql, *a: db.execute(sql, a).fetchone()
    systems = {r["code"]: r["system_type_id"] for r in db.execute("SELECT code, system_type_id FROM system_types")}
    types = {r["name"]: r["event_type_id"] for r in db.execute("SELECT name, event_type_id FROM event_types")}
    source = q("""INSERT INTO data_sources(source_code,building_id,connector_name,connector_version)
                  VALUES ('SRC-CHAR-CHAT',1,'char','1.0') RETURNING source_id""")["source_id"]
    assets = {}
    for code, system, kind in (("CHAR-DOOR-1", "ACCESS_CONTROL", "door_reader"), ("CHAR-DOOR-2", "ACCESS_CONTROL", "door_reader"),
                               ("CHAR-CAM-1", "CCTV", "camera"), ("CHAR-CAM-2", "CCTV", "camera")):
        assets[code] = q("""INSERT INTO assets(asset_code,name,asset_type,system_type_id,location_id)
                            VALUES (%s,%s,%s,%s,1) RETURNING asset_id""", code, f"Char {code}", kind, systems[system])["asset_id"]
        db.execute("INSERT INTO asset_external_ids(source_id,external_id,asset_id) VALUES (%s,%s,%s)",
                   (source, f"EXT-{code}", assets[code]))
    for code, etype, ts, ident in (
            ("CHAR-DOOR-1", "door_opened", "2026-11-01T19:30:00Z", "D1"), ("CHAR-DOOR-1", "door_opened", "2026-11-01T21:15:00Z", "D2"),
            ("CHAR-DOOR-2", "door_opened", "2026-11-02T20:45:00Z", "D3"), ("CHAR-DOOR-2", "door_opened", "2026-11-02T08:00:00Z", "D4"),
            ("CHAR-CAM-1", "camera_offline", "2026-11-01T03:00:00Z", "C1"), ("CHAR-CAM-1", "camera_online", "2026-11-01T04:00:00Z", "C2"),
            ("CHAR-CAM-1", "camera_offline", "2026-11-02T03:00:00Z", "C3"), ("CHAR-CAM-1", "camera_online", "2026-11-02T03:30:00Z", "C4"),
            ("CHAR-CAM-2", "camera_offline", "2026-11-01T10:00:00Z", "C5"), ("CHAR-CAM-2", "camera_online", "2026-11-01T11:00:00Z", "C6")):
        db.execute("""INSERT INTO event_records(asset_id,event_type_id,ts,severity,source_id,source_event_id)
                      VALUES (%s,%s,%s,'info',%s,%s)""", (assets[code], types[etype], ts, source, ident))


def _user(db, email, role_id):
    user_id = db.execute("""INSERT INTO users(email,display_name,password_hash,status)
                            VALUES (%s,%s,'test-only','active') RETURNING user_id""", (email, email)).fetchone()["user_id"]
    db.execute("INSERT INTO user_roles(user_id,role_id) VALUES (%s,%s)", (user_id, role_id))
    token = secrets.token_urlsafe(32)
    db.execute("INSERT INTO user_sessions(user_id,token_hash,expires_at) VALUES (%s,%s,now()+interval '8 hours')",
               (user_id, hashlib.sha256(token.encode()).hexdigest()))
    return token


def _role(db, name, permissions, scopes):
    role_id = db.execute("INSERT INTO roles(name,description,is_system) VALUES (%s,'chat characterisation',false) "
                         "RETURNING role_id", (name,)).fetchone()["role_id"]
    for permission in permissions:
        db.execute("INSERT INTO role_permissions(role_id,permission_code) VALUES (%s,%s)", (role_id, permission))
    for building_id, system in scopes:
        db.execute("INSERT INTO role_scopes(role_id,building_id,system_type_code) VALUES (%s,%s,%s)",
                   (role_id, building_id, system))
    return role_id


def seed_users(db):
    """Session tokens for: all-access admin, one-building doors user, all-buildings doors user, no chat.use."""
    admin_role = db.execute("SELECT role_id FROM roles WHERE name='Administrator'").fetchone()["role_id"]
    return {
        "admin": _user(db, "chat-admin@example.test", admin_role),
        "doors_main": _user(db, "chat-doors@example.test",
                            _role(db, "Char doors MAIN", ["chat.use", "analytics.run"], [(1, "ACCESS_CONTROL")])),
        # one role: all buildings, access control only (not a mixed-scope user)
        "doors_all": _user(db, "chat-doors-all@example.test",
                           _role(db, "Char doors ALL", ["chat.use", "analytics.run"], [(None, "ACCESS_CONTROL")])),
        "chat_only": _user(db, "chat-only@example.test", _role(db, "Char chat only", ["chat.use"], [(None, None)])),
        "no_chat": _user(db, "chat-none@example.test", _role(db, "Char no chat", ["alerts.view"], [(None, None)])),
        # mixed scope, two roles: (MAIN-TOWER, all systems) + (all buildings, access control); restricted since 3b
        "mixed": _user_roles(db, "chat-mixed@example.test", [
            _role(db, "Char mixed MAIN all systems", ["chat.use", "analytics.run"], [(1, None)]),
            _role(db, "Char mixed ALL doors", ["chat.use", "analytics.run"], [(None, "ACCESS_CONTROL")])]),
    }


def _user_roles(db, email, role_ids):
    token = _user(db, email, role_ids[0])
    for role_id in role_ids[1:]:
        db.execute("INSERT INTO user_roles(user_id,role_id) SELECT user_id,%s FROM users WHERE email=%s", (role_id, email))
    return token


class ChatEnv:
    def __init__(self, db, tokens):
        from fastapi.testclient import TestClient
        import app.main as main
        self.db, self.tokens, self.main = db, tokens, main
        self.client = TestClient(main.api)          # no lifespan: the background alert loop never starts

    def post(self, path, body, user="admin"):
        headers = {"Authorization": f"Bearer {self.tokens[user]}"} if user else {}
        return self.client.post(path, json=body, headers=headers)

    def get(self, path, user="admin"):
        return self.client.get(path, headers={"Authorization": f"Bearer {self.tokens[user]}"} if user else {})


_UUID = re.compile(r"[0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12}(?![0-9a-f])")   # also trace ids, res_<hex>
VOLATILE_KEYS = {"result_id", "request_id", "run_id", "trace_id", "generated_at", "executed_at", "computed_at",
                 "latency_ms", "duration_ms", "elapsed_ms", "created_at", "url"}


def normalise(value):
    """Replace run-dependent values (uuids, wall-clock times, latency) with placeholders."""
    if isinstance(value, dict):
        return {k: ("<volatile>" if k in VOLATILE_KEYS else normalise(v)) for k, v in sorted(value.items())}
    if isinstance(value, list):
        return [normalise(v) for v in value]
    if isinstance(value, str):
        return _UUID.sub("<uuid>", value)
    return value


def check_golden(name, response, **extra):
    """Compare {status, body, **extra} with golden/<name>.json, or write it to ANZMA_GOLDEN_OUT."""
    try:
        body = response.json()
    except ValueError:
        body = {"_text": response.text}
    actual = {"status": response.status_code, "body": normalise(body), **extra}
    out = os.getenv("ANZMA_GOLDEN_OUT")
    if out:
        Path(out).mkdir(parents=True, exist_ok=True)
        (Path(out) / f"{name}.json").write_text(json.dumps(actual, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
                                                encoding="utf-8")
        return actual
    path = GOLDEN / f"{name}.json"
    assert path.exists(), f"missing golden {path.name}; generate with ANZMA_GOLDEN_OUT"
    assert actual == json.loads(path.read_text(encoding="utf-8")), f"chat behaviour changed vs golden/{path.name}"
    return actual
