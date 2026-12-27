"""Charts stage 4: replay of records refused as ASSET_UNRESOLVED, through the normal ingestion checks, over an in-memory store.
The SQL and the whole path: tests/integration/test_replay.py."""
from __future__ import annotations

import logging
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # tests/ (for fakes)
from app.boxes.db import api as db_api  # noqa: E402
from app.boxes.ingestion.api import IngestionError, asset_sync  # noqa: E402
from app.boxes.ingestion.impl import batches  # noqa: E402
from app.boxes.ingestion.types import ExternalAssetMapping, IdentityMappings  # noqa: E402
from fakes.db import FakeDb  # noqa: E402

NOW = datetime.now(timezone.utc).replace(microsecond=0)
SOURCE = {"source_id": 7, "source_code": "src", "building_id": 1, "building_code": "B1", "status": "ACTIVE",
          "max_backdate_days": 90}


def ago(days):
    return (NOW - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def event(event_id, observed_at, event_type="door_opened", **over):
    return {"record_type": "event", "asset": {"external_id": "d1"}, "source_event_id": event_id, "event_type": event_type,
            "observed_at": observed_at, **over}


class Store:
    """The replay reads and writes of the DB box, and a cursor answering the SQL of the normal ingestion checks."""

    def __init__(self):
        self.source, self.scopes = dict(SOURCE), ["ingest:event", "ingest:telemetry", "ingest:state"]
        self.pending, self.events, self.batches, self.rejections, self.marked, self.statements = [], {}, [], [], {}, []
        self.batch_ids = []
        self.row = None
        self.runs, self.live_links = set(), False   # runs: the test_data flag of each discovery run of the source

    def source_has_run(self, cur, source_id, test_data):
        return test_data in self.runs

    def live_discovery_run_exists(self, cur):
        return False in self.runs

    def has_links(self, cur, origin):
        return origin == "discovery" and self.live_links

    def refused(self, record, *, received_days_ago=1, copies=1):
        first = 1 + sum(len(p["rejection_ids"]) for p in self.pending)
        self.pending.append({"rejection_ids": list(range(first, first + copies)), "payload": record,
                             "first_received_at": NOW - timedelta(days=received_days_ago)})

    # db api
    def replay_schema_ready(self, cur):
        return True

    def lock_replay_source(self, cur, code):
        return dict(self.source) if code == self.source["source_code"] else None

    def active_source_scopes(self, cur, source_id):
        return list(self.scopes)

    def pending_replay(self, cur, source_id, building_id, record_types, limit):
        open_ = [p for p in self.pending if p["rejection_ids"][0] not in self.marked and p["payload"]["record_type"] in record_types]
        return open_[:limit]

    def mark_replayed(self, cur, rejection_ids, batch_pk):
        assert not set(rejection_ids) & set(self.marked), "a rejection was replayed twice"
        self.marked.update(dict.fromkeys(rejection_ids, batch_pk))

    # cursor
    def cursor(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def commit(self):
        pass

    def close(self):
        pass

    def fetchone(self):
        return self.row

    def execute(self, sql, params=()):
        sql, self.row = " ".join(sql.split()), None
        self.statements.append(sql)
        if sql.startswith("SELECT t.event_type_id"):
            self.row = {"event_type_id": 1, "compatible": params[1] == "door_opened"}
        elif sql.startswith("SELECT m.metric_id"):
            self.row = {"metric_id": 1, "unit": "C", "min_plausible": None, "max_plausible": None, "compatible": True}
        elif sql.startswith("INSERT INTO ingestion_batches"):
            self.batch_ids.append(params[1])
            self.batches.append({"received_at": params[4], "connector_name": params[6], "delivery_mode": params[8]})
            self.row = {"ingestion_batch_id": len(self.batches)}
        elif sql.startswith("INSERT INTO event_records"):
            if params[7] not in self.events:
                self.events[params[7]] = {"event_type_id": params[1], "ts": params[2], "severity": params[3],
                                          "details": {}, "received_at": params[6]}
                self.row = {"event_id": len(self.events)}
        elif sql.startswith("SELECT event_type_id, severity, details, ts FROM event_records"):
            self.row = self.events.get(params[1])
        elif sql.startswith("INSERT INTO ingestion_rejections"):
            self.rejections.append({"external_id": params[2], "reason": params[5]})
        else:
            assert sql.startswith("UPDATE ingestion_batches"), sql


@pytest.fixture
def store(monkeypatch):
    s = Store()
    for name in ("replay_schema_ready", "lock_replay_source", "active_source_scopes", "pending_replay", "mark_replayed",
                 "source_has_run", "live_discovery_run_exists", "has_links"):
        monkeypatch.setattr(db_api, name, getattr(s, name), raising=False)
    monkeypatch.setattr(IdentityMappings, "resolve_asset",
                        lambda self, *, source_code, external_id: ExternalAssetMapping(7, source_code, external_id, 5, "A", "door", "ACCESS_CONTROL", 1, "B1", 2))
    return s


def replay(store, code="src", accept_test_data=False):
    db = FakeDb()
    db.connection = lambda **_: store
    return asset_sync(db).replay_unresolved(code, accept_test_data=accept_test_data)


def counts(out):
    return out["accepted"], out["duplicate"], out["rejected"]


def test_refused_records_are_stored_once_and_a_second_replay_writes_nothing(store):
    store.refused(event("e1", ago(2)), copies=3)   # sent three times before the link existed
    assert counts(replay(store)) == (1, 0, 0)
    assert list(store.events) == ["e1"] and sorted(store.marked) == [1, 2, 3]
    assert counts(replay(store)) == (0, 0, 0) and len(store.batches) == 1


def test_a_record_the_source_already_delivered_is_a_duplicate(store):
    store.refused(event("e1", ago(2)))
    store.events["e1"] = {"event_type_id": 1, "ts": NOW - timedelta(days=2), "severity": "info", "details": {}}
    assert counts(replay(store)) == (0, 1, 0)


def test_age_is_measured_from_the_first_receipt_and_the_fact_keeps_that_time(store):
    store.refused(event("old-but-in-time", ago(120)), received_days_ago=60)
    store.refused(event("too-old-when-sent", ago(160)), received_days_ago=60)
    assert counts(replay(store)) == (1, 0, 1)
    assert store.events["old-but-in-time"]["received_at"] == NOW - timedelta(days=60)
    assert [r["reason"] for r in store.rejections] == ["TIMESTAMP_TOO_OLD"]


@pytest.mark.parametrize("record, reason", [
    (event("x", ago(1), "motion_detected"), "EVENT_NOT_COMPATIBLE"),
    (event("x", "yesterday"), "INVALID_TIMESTAMP"),
    ({"record_type": "telemetry", "asset": {"external_id": "d1"}, "metric_code": "temperature", "value": 1, "unit": "F",
      "observed_at": ago(1)}, "UNIT_MISMATCH"),
    ({"record_type": "telemetry", "asset": {"external_id": "d1"}, "metric_code": "temperature", "value": 10 ** 400, "unit": "C",
      "observed_at": ago(1)}, "INVALID_VALUE"),
    (event("x", ago(1), severity="\u0131nfo"), "SCHEMA_INVALID"),   # upper() is INFO, lower() is not info
])
def test_a_record_that_fails_for_another_reason_is_recorded_and_not_retried(store, record, reason):
    store.refused(record)
    assert counts(replay(store)) == (0, 0, 1)
    assert store.rejections == [{"external_id": "d1", "reason": reason}] and list(store.marked) == [1]
    assert counts(replay(store)) == (0, 0, 0) and len(store.rejections) == 1


def test_the_replay_batch_is_marked_and_the_source_health_is_not_touched(store):
    store.refused(event("e1", ago(2)))
    replay(store)
    assert store.batches[0]["connector_name"] == "anzma.core-replay" and store.batches[0]["delivery_mode"] == "BACKFILL"
    assert not [s for s in store.statements if "data_sources" in s]


def test_record_kinds_without_an_active_key_scope_wait(store):
    store.refused(event("e1", ago(2)))
    store.scopes = []
    assert counts(replay(store)) == (0, 0, 0) and not store.batches and not store.marked
    store.scopes = ["ingest:event"]
    assert counts(replay(store)) == (1, 0, 0)


@pytest.mark.parametrize("status, code, expected", [("DISABLED", "src", "SOURCE_DISABLED"), ("ERROR", "src", "SOURCE_DISABLED"),
                                                    ("ACTIVE", "other", "SOURCE_NOT_FOUND")])
def test_a_disabled_or_unknown_source_is_refused(store, status, code, expected):
    store.source["status"] = status
    store.refused(event("e1", ago(2)))
    with pytest.raises(IngestionError) as err:
        replay(store, code)
    assert err.value.code == expected and not store.batches


@pytest.mark.parametrize("runs, accept, live_links, stored", [
    ({True, False}, True, False, 0),   # a lab run, then a live run: the refused records may be lab records
    ({True}, False, False, 0),         # the test switch is off
    ({True}, True, True, 0),           # live discovery links exist
    ({True}, True, False, 1),
    ({False}, False, False, 1),
])
def test_test_data_never_reaches_live_assets(store, runs, accept, live_links, stored):
    store.refused(event("e1", ago(2)))
    store.runs, store.live_links = runs, live_links
    assert counts(replay(store, accept_test_data=accept)) == (stored, 0, 0)
    assert len(store.events) == stored and len(store.batches) == stored and len(store.marked) == stored


def test_refusals_are_warned_with_the_batch_id_and_no_payload(store, caplog):
    store.refused(event("payload-canary", ago(1), "motion_detected"))
    with caplog.at_level(logging.WARNING):
        replay(store)
    [record] = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert "src" in record.getMessage() and "1" in record.getMessage() and str(store.batch_ids[0]) in record.getMessage()
    assert "canary" not in caplog.text


def test_a_source_may_not_use_the_reserved_replay_batch_name(store):
    body = {"batch_id": "7d444840-9dc0-11d1-b245-5ffdce74fad2", "contract_version": "1.0", "building_code": "B1", "records": [],
            "sent_at": ago(0), "source": {"source_code": "src", "connector": {"name": "anzma.core-replay", "version": "1"}}}
    store.row = None
    cur = store
    cur.fetchone = lambda: {"building_id": 1} if cur.statements[-1].startswith("SELECT building_id") else None
    store.execute = lambda sql, params=(): store.statements.append(" ".join(sql.split()))
    with pytest.raises(IngestionError) as err:
        batches.process_batch(cur, dict(SOURCE), body, NOW)
    assert (err.value.status, err.value.code) == (422, "SCHEMA_INVALID")
    assert not [s for s in store.statements if s.startswith(("INSERT", "UPDATE"))]
