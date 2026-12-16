"""Core side of inventory/1.1 (app/boxes/ingestion/impl/inventory.py and the box methods): receipt validation, promotion
rule, immutability behaviour and the guarantee that an incomplete snapshot never replaces or retires anything.
The box runs over an in-memory stand-in for the DB box's inventory functions: no database is touched."""
from __future__ import annotations

import copy
from contextlib import contextmanager
from datetime import datetime, timezone

import pytest

from app.boxes.db import api as db_api
from app.boxes.ingestion.api import IngestionError
from app.boxes.ingestion.impl import batches, box as box_module, inventory as inv

T0 = "2026-12-14T10:00:00Z"
T1 = "2026-12-14T11:00:00Z"
DIGEST = "sha256:" + "cd" * 32
AUTH = "Bearer azk_0123456789ab_" + "A" * 40


def body(*, snapshot_id="s-1", generated_at=T0, complete=True, issues=(), origin="lab_restored_backup",
         scope="local_server", local=None, site="not_assessed", assets=None, digest=None, source="src"):
    assets = [{"external_id": "A1", "asset_type": "device", "name": "AHU", "parent_external_id": None, "location": None,
               "metadata": None}] if assets is None else assets
    b = {"contract_version": "inventory/1.1", "snapshot_id": snapshot_id, "source_code": source,
         "connector_id": "vendor.conn", "connector_version": "1.0.0", "generated_at": generated_at, "complete": complete,
         "blocking_issues": [{"kind": k, "code": c, "count": n} for k, c, n in issues], "assets": assets,
         "points": [], "evidence_origin": origin, "scope": scope,
         "coverage": {"local": local or ("complete" if complete else "incomplete"), "site": site},
         "evidence_digest": digest}
    b["content_hash"] = inv.content_hash(b)
    return b


SUB = ("unavailable_reference", "subordinate_server_unavailable", 68)
HIST = ("error_code", "INVALID_REFERENCE", 24)


def incomplete(**kw):
    return body(complete=False, issues=kw.pop("issues", (SUB,)), site="incomplete", **kw)


# ----------------------------------------------------------------------------- validator
def test_valid_snapshot_is_accepted_and_sorted_issues_kept():
    s = inv.validate_snapshot(incomplete(issues=(SUB, HIST)), source_code="src")
    assert s.issues == tuple(sorted([SUB, HIST])) and not s.complete and s.evidence_origin == "lab_restored_backup"


@pytest.mark.parametrize("mutate, code", [
    (lambda b: b.update(contract_version="inventory/1.0"), "ORIGIN_REQUIRED"),
    (lambda b: b.update(contract_version="inventory/9.9"), "CONTRACT_VERSION_UNSUPPORTED"),
    (lambda b: b.update(evidence_origin="elsewhere"), "ORIGIN_REQUIRED"),
    (lambda b: b.update(source_code="other"), "SOURCE_MISMATCH"),
    (lambda b: b.update(complete=False), "SNAPSHOT_INVALID"),
    (lambda b: b.update(scope="site_wide", coverage={"local": "complete", "site": "complete"}), "HASH_MISMATCH"),
    (lambda b: b.update(extra=1), "SNAPSHOT_INVALID"),
])
def test_rejections_carry_fixed_codes(mutate, code):
    b = body()
    mutate(b)
    with pytest.raises(inv.InventoryRejected) as e:
        inv.validate_snapshot(b, source_code="src")
    assert e.value.code == code


def test_missing_origin_field_is_rejected_not_defaulted():
    b = body()
    del b["evidence_origin"]
    with pytest.raises(inv.InventoryRejected):
        inv.validate_snapshot(b, source_code="src")


def test_coverage_rules_are_rechecked_by_core_even_with_a_valid_hash():
    cases = [
        body(scope="local_server", site="complete"),                                       # local never claims the site
        body(scope="site_wide", site="complete", complete=False, issues=(SUB,), local="incomplete"),
        body(complete=False, issues=(HIST,), local="complete", site="incomplete"),         # History forces local incomplete
        body(complete=True, local="incomplete"),
    ]
    for b in cases:
        with pytest.raises(inv.InventoryRejected) as e:
            inv.validate_snapshot(b, source_code="src")
        assert e.value.code in {"COVERAGE_INCONSISTENT", "SNAPSHOT_INVALID"}


def test_hash_tamper_and_structure_rules():
    b = body(origin="lab_restored_backup")
    b["evidence_origin"] = "live_customer_site"          # lab relabelled as live after hashing
    with pytest.raises(inv.InventoryRejected) as e:
        inv.validate_snapshot(b, source_code="src")
    assert e.value.code == "HASH_MISMATCH"
    dup = [{"external_id": "A1", "asset_type": "d", "name": None, "parent_external_id": None, "location": None, "metadata": None}] * 2
    with pytest.raises(inv.InventoryRejected):
        inv.validate_snapshot(body(assets=dup), source_code="src")
    live = [{"external_id": "A1", "asset_type": "d", "name": None, "parent_external_id": None, "location": None,
             "metadata": {"value": 1}}]
    with pytest.raises(inv.InventoryRejected):
        inv.validate_snapshot(body(assets=live), source_code="src")


def test_rejection_messages_never_echo_ids_or_names():
    assets = [{"external_id": "SECRET-ID", "asset_type": "d", "name": "SECRET-NAME", "parent_external_id": "NOPE",
               "location": None, "metadata": None}]
    with pytest.raises(inv.InventoryRejected) as e:
        inv.validate_snapshot(body(assets=assets), source_code="src")
    assert "SECRET" not in e.value.message and "NOPE" not in e.value.message


# ----------------------------------------------------------------------------- promotion rule
def _p(b, current=None):
    return inv.promotion_decision(inv.validate_snapshot(b, source_code="src"), current_authoritative_generated_at=current)


def test_only_complete_local_server_snapshots_are_promoted():
    assert _p(body()) == inv.Promotion(True, "complete_local_server")


def test_snapshots_with_unavailable_subordinates_are_never_promoted_even_if_local_is_complete():
    b = body(complete=False, issues=(SUB,), local="complete", site="incomplete")
    assert _p(b) == inv.Promotion(False, "blocking_issues_present")


def test_history_errors_block_local_promotion():
    assert _p(incomplete(issues=(HIST,))) == inv.Promotion(False, "blocking_issues_present")
    assert _p(incomplete(issues=(SUB, HIST))).authoritative is False


def test_site_wide_is_never_promoted_in_this_phase():
    assert _p(body(scope="site_wide", site="complete")) == inv.Promotion(False, "site_wide_promotion_not_approved")


def test_older_complete_snapshot_does_not_replace_a_newer_authoritative_one():
    cur = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
    assert _p(body(generated_at=T1), current=cur) == inv.Promotion(False, "not_newer_than_authoritative")
    assert _p(body(generated_at="2026-12-14T13:00:00Z"), current=cur).authoritative


# ----------------------------------------------------------------------------- the box over an in-memory store
class Store:
    def __init__(self):
        self.snapshots, self.authority, self.log, self.next_pk = {}, {}, [], 1


class Cur:
    def __enter__(self): return self
    def __exit__(self, *a): return False


class Conn:
    def __init__(self, store): self.store = store
    def cursor(self): return Cur()
    def commit(self): self.store.log.append("commit")
    def rollback(self): self.store.log.append("rollback")
    def close(self): pass
    def __enter__(self): return self
    def __exit__(self, *a): return False


class Db:
    def __init__(self, store): self.store = store
    def connection(self, **_): return Conn(self.store)


class NoLimit:
    def retry_after(self, key): return None


SOURCE = {"source_id": 7, "source_code": "src", "scopes": ["ingest:inventory"]}


@pytest.fixture
def world(monkeypatch):
    store = Store()
    monkeypatch.setattr(batches, "authenticate", lambda cur, a: dict(SOURCE))
    monkeypatch.setattr(db_api, "inventory_schema_ready", lambda cur: True)
    monkeypatch.setattr(db_api, "lock_inventory_source", lambda cur, sid: store.log.append("lock"))
    monkeypatch.setattr(db_api, "find_inventory_snapshot",
                        lambda cur, sid, snap: next((r for r in store.snapshots.values() if r["snapshot_id"] == snap), None))

    def auth_at(cur, sid, origin, scope):
        pk = store.authority.get((sid, origin, scope))
        return store.snapshots[pk]["generated_at"] if pk else None
    monkeypatch.setattr(db_api, "authoritative_generated_at", auth_at)

    def insert(cur, sid, snap, *, authority, authority_reason):
        pk = store.next_pk; store.next_pk += 1
        store.snapshots[pk] = {**snap, "authority": authority, "authority_reason": authority_reason, "snapshot_pk": pk,
                               "asset_count": len(snap["assets"]), "point_count": len(snap["points"])}
        return pk
    monkeypatch.setattr(db_api, "insert_inventory_snapshot", insert)
    monkeypatch.setattr(db_api, "set_inventory_authority",
                        lambda cur, sid, origin, scope, pk: store.authority.__setitem__((sid, origin, scope), pk))
    monkeypatch.setattr(db_api, "inventory_state", lambda cur, sid: {
        o: {"latest": None, "authoritative_local_server": None} for o in inv.EVIDENCE_ORIGINS})
    return store, box_module.IngestionImpl(Db(store), NoLimit(), "1.2.0")


def test_complete_local_snapshot_is_stored_and_promoted(world):
    store, ingest = world
    out = ingest.submit_inventory_snapshot(AUTH, body())
    assert not out.replay and out.result["authority"] == "authoritative_local"
    assert out.result["coverage"] == {"local": "complete", "site": "not_assessed"} and out.result["scope"] == "local_server"
    assert store.authority == {(7, "lab_restored_backup", "local_server"): 1}


def test_incomplete_snapshot_is_observed_and_does_not_replace_authoritative_inventory(world):
    store, ingest = world
    ingest.submit_inventory_snapshot(AUTH, body(snapshot_id="good", generated_at=T0))
    out = ingest.submit_inventory_snapshot(AUTH, incomplete(snapshot_id="bad", generated_at=T1, issues=(SUB, HIST)))
    assert out.result["authority"] == "observed" and out.result["authority_reason"] == "blocking_issues_present"
    assert out.result["coverage"] == {"local": "incomplete", "site": "incomplete"}
    assert store.authority == {(7, "lab_restored_backup", "local_server"): 1}        # still the earlier complete one
    assert [r["snapshot_id"] for r in store.snapshots.values()] == ["good", "bad"]   # the partial one is kept, as observed
    assert {i["code"] for i in out.result["blocking_issues"]} == {"subordinate_server_unavailable", "INVALID_REFERENCE"}


def test_a_partial_snapshot_with_fewer_assets_cannot_retire_or_shrink_anything(world, monkeypatch):
    store, ingest = world
    touched = ("assets", "asset_external_ids", "connector_discovered_assets")   # tables the inventory store must never write
    ingest.submit_inventory_snapshot(AUTH, body(snapshot_id="full", assets=[
        {"external_id": n, "asset_type": "d", "name": None, "parent_external_id": None, "location": None, "metadata": None}
        for n in ("A1", "A2", "A3")]))
    ingest.submit_inventory_snapshot(AUTH, incomplete(snapshot_id="partial"))
    assert store.snapshots[1]["asset_count"] == 3 and len(store.snapshots[1]["assets"]) == 3   # untouched, immutable
    assert store.snapshots[2]["authority"] == "observed"
    import inspect
    from app.boxes.db.impl import inventory_rows
    src = inspect.getsource(inventory_rows)
    assert all(f"UPDATE {t}" not in src and f"DELETE FROM {t}" not in src and f"INSERT INTO {t}" not in src for t in touched)
    assert "DELETE FROM" not in src and "UPDATE inventory_snapshot" not in src   # inserts only (the tables also refuse them)


def test_lab_and_live_never_share_an_authority_pointer(world):
    store, ingest = world
    ingest.submit_inventory_snapshot(AUTH, body(snapshot_id="lab", origin="lab_restored_backup"))
    ingest.submit_inventory_snapshot(AUTH, body(snapshot_id="live", origin="live_customer_site"))
    assert set(store.authority) == {(7, "lab_restored_backup", "local_server"), (7, "live_customer_site", "local_server")}


def test_site_wide_snapshot_is_stored_but_never_authoritative(world):
    store, ingest = world
    out = ingest.submit_inventory_snapshot(AUTH, body(scope="site_wide", site="complete"))
    assert out.result["authority"] == "observed" and out.result["authority_reason"] == "site_wide_promotion_not_approved"
    assert store.authority == {}


def test_replay_returns_the_stored_snapshot_and_changed_content_is_a_conflict(world):
    store, ingest = world
    first = ingest.submit_inventory_snapshot(AUTH, body())
    again = ingest.submit_inventory_snapshot(AUTH, body())
    assert again.replay and again.result["content_hash"] == first.result["content_hash"] and len(store.snapshots) == 1
    with pytest.raises(IngestionError) as e:
        ingest.submit_inventory_snapshot(AUTH, body(origin="live_customer_site"))   # same snapshot_id, other content
    assert e.value.status == 409 and e.value.code == "SNAPSHOT_ID_REUSED" and len(store.snapshots) == 1


def test_inventory_1_0_is_refused_with_the_origin_message(world):
    _, ingest = world
    old = body()
    old["contract_version"] = "inventory/1.0"
    with pytest.raises(IngestionError) as e:
        ingest.submit_inventory_snapshot(AUTH, old)
    assert e.value.status == 422 and e.value.code == "ORIGIN_REQUIRED"


def test_credential_without_the_inventory_scope_is_refused_before_anything_is_stored(world, monkeypatch):
    store, ingest = world
    monkeypatch.setattr(batches, "authenticate", lambda cur, a: {**SOURCE, "scopes": ["ingest:telemetry"]})
    with pytest.raises(IngestionError) as e:
        ingest.submit_inventory_snapshot(AUTH, body())
    assert e.value.status == 403 and e.value.code == "SCOPE_DENIED" and not store.snapshots
    with pytest.raises(IngestionError) as e2:
        ingest.inventory_state(AUTH)
    assert e2.value.status == 403


def test_snapshot_for_another_source_is_refused(world):
    store, ingest = world
    with pytest.raises(IngestionError) as e:
        ingest.submit_inventory_snapshot(AUTH, body(source="other"))
    assert e.value.status == 422 and e.value.code == "SOURCE_MISMATCH" and not store.snapshots


def test_state_view_names_local_and_site_coverage_separately(world, monkeypatch):
    store, ingest = world
    row = {"snapshot_id": "s", "content_hash": "sha256:" + "0" * 64, "evidence_origin": "lab_restored_backup",
           "scope": "local_server", "complete": False, "local_coverage": "incomplete", "site_coverage": "incomplete",
           "generated_at": datetime(2026, 12, 14, tzinfo=timezone.utc), "authority": "observed",
           "authority_reason": "blocking_issues_present", "evidence_digest": None, "asset_count": 3, "point_count": 0,
           "issues": [{"kind": "unavailable_reference", "code": "subordinate_server_unavailable", "count": 68}]}
    monkeypatch.setattr(db_api, "inventory_state", lambda cur, sid: {
        "lab_restored_backup": {"latest": row, "authoritative_local_server": None},
        "live_customer_site": {"latest": None, "authoritative_local_server": None}})
    state = ingest.inventory_state(AUTH)
    lab = state["origins"]["lab_restored_backup"]
    assert lab["latest"]["coverage"] == {"local": "incomplete", "site": "incomplete"}
    assert lab["authoritative_local_server"] is None and state["origins"]["live_customer_site"]["latest"] is None
    assert lab["latest"]["blocking_issues"][0]["count"] == 68


def test_source_code_match_is_exact_and_uppercase_core_codes_are_allowed():
    inv.validate_snapshot(body(source="EBO-P5000"), source_code="EBO-P5000")
    with pytest.raises(inv.InventoryRejected) as e:           # "a" and "A" can be two different Core sources
        inv.validate_snapshot(body(source="ebo-p5000"), source_code="EBO-P5000")
    assert e.value.code == "SOURCE_MISMATCH"
