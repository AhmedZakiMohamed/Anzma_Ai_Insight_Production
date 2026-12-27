"""EBO ``discover_nodes`` (discovery.raw_tree): paging, retry and cursor safety, state between walks, and the real runtime walk.
Fake EWS only (no network)."""
from __future__ import annotations

import json
import threading
import time

import pytest

from app.boxes.ingestion.impl.inventory import validate_snapshot
from connectors.ebo_ews import discovery as disc
from connectors.ebo_ews.client import EwsTransportError
from connectors.ebo_ews.registration import registration
from connectors.runtime.config import InMemorySecretStore, InstanceConfig
from connectors.runtime.discovery import Discoverer, DiscoveryError
from connectors.runtime.lifecycle import Instance
from connectors.sdk.inventory_v12 import parse_snapshot
from tests.unit.test_ebo_ews import TREE, FakeEws, connector, it

ALL_NODES = {"00/Srv": None, "00/Srv/Plant": "00/Srv", "00/Srv/Top": "00/Srv", "00/Srv/Plant/AHU1": "00/Srv/Plant",
             "00/Srv/Plant/Prog": "00/Srv/Plant", "00/Srv/Plant/Floor1": "00/Srv/Plant",
             "00/Srv/Plant/Floor1/VAV1": "00/Srv/Plant/Floor1"}


def wide_tree(n):
    tree = {"00/Srv": [it(f"00/Srv/F{i:05d}", typ="folder") for i in range(n)]}
    tree.update({f"00/Srv/F{i:05d}": [it(f"11/Srv/F{i:05d}/V", typ="double")] for i in range(n)})
    return tree


def walk_nodes(conn, limit=100, retries=0):
    """Every page of one walk; a transport error re-sends the same cursor, as the runtime does."""
    pages, cursor = [], None
    while True:
        try:
            page = conn.discover_nodes(cursor=cursor, limit=limit)
        except EwsTransportError:
            assert retries > 0
            retries -= 1
            continue
        pages.append(page)
        cursor = page.next_cursor
        if cursor is None:
            return pages


def parents(pages):
    nodes = [n for p in pages for n in p.items]
    ids = [n.external_id for n in nodes]
    assert len(ids) == len(set(ids)), "a node was returned twice"
    return {n.external_id: n.parent_external_id for n in nodes}


class Flaky(FakeEws):
    """Raises a transport error on the container listing calls numbered in ``fail`` (1-based)."""

    def __init__(self, *a, fail=(), **kw):
        super().__init__(*a, **kw)
        self.fail, self.listings = set(fail), 0

    def get_container_items(self, ids, more_data_ref=None):
        self.listings += 1
        if self.listings in self.fail:
            raise EwsTransportError("synthetic")
        return super().get_container_items(ids, more_data_ref)


# ----------------------------------------------------------------------------- paging
@pytest.mark.parametrize("limit,batch", [(1, 1), (2, 5), (3, 2), (100, 1), (100, 5)])
def test_every_container_once_with_its_parent_and_no_page_over_the_limit(limit, batch):
    conn, _ = connector(container_batch=batch)
    pages = walk_nodes(conn, limit)
    assert parents(pages) == ALL_NODES
    assert all(len(p.items) <= limit and p.complete for p in pages)


def test_a_wide_tree_is_paged_although_its_queue_would_not_fit_an_encoded_cursor():
    conn, _ = connector(FakeEws(wide_tree(1500)), container_batch=50, max_nodes=10_000)
    pages = walk_nodes(conn, 200)
    assert len(parents(pages)) == 1501 and max(len(p.items) for p in pages) <= 200 and len(pages) > 7
    assert all(p.next_cursor is None or len(p.next_cursor) < 64 for p in pages) and pages[-1].complete


def test_a_slow_call_stops_after_one_batch():
    conn, fake = connector(container_batch=1)
    ticks = iter(range(0, 10_000, int(disc.NODE_CALL_SECONDS)))
    conn._discoverer._clock = lambda: next(ticks)
    pages = walk_nodes(conn, 100)
    assert parents(pages) == ALL_NODES and all(len(p.items) == 1 for p in pages)


# ----------------------------------------------------------------------------- failures and retries
@pytest.mark.parametrize("limit,page_size", [(100, None), (2, None), (100, 1)])
def test_a_failure_at_any_listing_call_then_a_retry_loses_and_duplicates_nothing(limit, page_size):
    probe = Flaky(page_size=page_size)
    conn, _ = connector(probe, container_batch=1)
    walk_nodes(conn, limit)
    for n in range(1, probe.listings + 1):
        conn, _ = connector(Flaky(page_size=page_size, fail={n}), container_batch=1)
        assert parents(walk_nodes(conn, limit, retries=1)) == ALL_NODES, f"failure at listing call {n}"


def test_a_failed_call_leaves_the_tree_and_the_cursor_as_they_were():
    fake = Flaky()
    conn, _ = connector(fake, container_batch=1)
    first = conn.discover_nodes(limit=2)
    before = conn.raw_nodes()
    fake.fail = {fake.listings + 2}                       # the second listing of the next call: one node is already appended
    with pytest.raises(EwsTransportError):
        conn.discover_nodes(cursor=first.next_cursor, limit=100)
    assert conn.raw_nodes() == before
    assert conn.discover_nodes(cursor=first.next_cursor, limit=100).items


# ----------------------------------------------------------------------------- cursors
def test_a_cursor_is_refused_after_a_restart_on_another_instance_after_use_and_after_a_new_walk():
    a, _ = connector(container_batch=1)
    b, _ = connector(container_batch=1)                   # another instance, and also what a restarted runtime looks like
    first = a.discover_nodes(limit=1)
    for cursor in (first.next_cursor, "garbage", ""):
        with pytest.raises(disc.InvalidCursor):
            b.discover_nodes(cursor=cursor, limit=1)
    assert b.raw_nodes() == ()
    b.discover_nodes(limit=1)
    with pytest.raises(disc.InvalidCursor):
        b.discover_nodes(cursor=first.next_cursor, limit=1)          # same page number, another walk
    second = a.discover_nodes(cursor=first.next_cursor, limit=1)
    with pytest.raises(disc.InvalidCursor):
        a.discover_nodes(cursor=first.next_cursor, limit=1)          # already used
    a.discover_nodes(limit=1)
    with pytest.raises(disc.InvalidCursor):
        a.discover_nodes(cursor=second.next_cursor, limit=1)         # superseded by a new walk
    mid = a.discover_nodes(limit=1)
    a.discover_assets(limit=100)
    with pytest.raises(disc.InvalidCursor):
        a.discover_nodes(cursor=mid.next_cursor, limit=1)            # superseded by an asset walk


def test_two_instances_walked_alternately_do_not_mix():
    one, _ = connector(container_batch=1)
    two, _ = connector(FakeEws(wide_tree(5)), container_batch=1)
    seen, cursors, open_ = {1: [], 2: []}, {1: None, 2: None}, {1: one, 2: two}
    while open_:
        for key, conn in list(open_.items()):
            page = conn.discover_nodes(cursor=cursors[key], limit=1)
            seen[key] += page.items
            cursors[key] = page.next_cursor
            if page.next_cursor is None:
                del open_[key]
    assert {n.external_id for n in seen[1]} == set(ALL_NODES) and len(seen[1]) == len(ALL_NODES)
    assert len(seen[2]) == 6 and not {n.external_id for n in seen[2]} & set(ALL_NODES) - {"00/Srv"}


def test_concurrent_walks_on_one_connector_end_whole_or_refused():
    class Slow(FakeEws):
        def get_container_items(self, ids, more_data_ref=None):
            time.sleep(0.001)
            return super().get_container_items(ids, more_data_ref)

    conn, _ = connector(Slow(), container_batch=1)
    outcomes = []

    def run():
        for _ in range(10):
            try:
                outcomes.append(parents(walk_nodes(conn, 2)) == ALL_NODES)
            except disc.InvalidCursor:
                outcomes.append("refused")

    threads = [threading.Thread(target=run) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(outcomes) == 30 and False not in outcomes


# ----------------------------------------------------------------------------- state between walks
def test_a_new_walk_sees_changes_and_forgets_the_old_caches_and_diagnostics():
    tree = {k: list(v) for k, v in TREE.items()}
    conn, _ = connector(FakeEws(tree, invalid={"00/Srv/Top"}))
    assert not walk_nodes(conn)[-1].complete
    ahu = "00/Srv/Plant/AHU1"
    old = {p.external_id for p in conn.discover_points(ahu, limit=100).items}
    conn._client.invalid = set()
    tree[ahu] = [it("11/Srv/Plant/AHU1/NewPoint", typ="double")]
    tree["00/Srv/Plant"] = [k for k in tree["00/Srv/Plant"] if k.id != "00/Srv/Plant/Prog"]
    pages = walk_nodes(conn)
    assert pages[-1].complete and set(parents(pages)) == set(ALL_NODES) - {"00/Srv/Plant/Prog"}
    new = {p.external_id for p in conn.discover_points(ahu, limit=100).items}
    assert new == {"11/Srv/Plant/AHU1/NewPoint"} != old
    d = conn._discoverer
    assert not conn.report.incomplete_reasons and not conn.report.error_codes
    assert "00/Srv/Plant/Prog" not in d._values | dict.fromkeys(d._requested | d._children_seen) and "prog" not in d._known


@pytest.mark.parametrize("fake,caps,reason", [
    (FakeEws(), {"max_nodes": 3}, disc.NODE_CAP),
    (FakeEws(), {"max_depth": 1}, disc.DEPTH_CAP),
    (FakeEws(timeouts={"00/Srv/Top": 9}), {}, disc.CONTAINER_TIMEOUT),
])
def test_caps_and_timeouts_are_never_reported_as_complete(fake, caps, reason):
    conn, _ = connector(fake, container_batch=1, **caps)
    pages = walk_nodes(conn, 1)
    assert not pages[-1].complete and conn.report.incomplete_reasons[reason]
    assert set(parents(pages)) < set(ALL_NODES)


# ----------------------------------------------------------------------------- the real runtime walk and Core's validator
def running(fake):
    reg = registration(client_factory=lambda config: fake)
    config = InstanceConfig("ebo-a", "anzma.ebo-ews", {"base_url": "https://ebo.example:8443", "user": "svc", "container_batch": 1},
                            {"password": "pw"}, source_code="ebo-fake", simulator=True)
    instance = Instance(config, reg, InMemorySecretStore({"pw": "x" * 12}))
    instance.start()
    return instance


def runtime_walk(instance):
    now = [1000.0]
    return Discoverer(600, clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s)).discover(instance)


def test_the_runtime_walk_gives_an_inventory_1_2_that_core_accepts():
    snap = json.loads(json.dumps(runtime_walk(running(FakeEws()))))
    assert (snap["contract_version"], snap["complete"], snap["evidence_origin"]) == ("inventory/1.2", True, "lab_restored_backup")
    parse_snapshot(snap)
    validate_snapshot(snap, source_code="ebo-fake")
    assert {a["external_id"]: a["parent_external_id"] for a in snap["assets"]} == ALL_NODES
    assert len(snap["points"]) == 7 and len({p["external_id"] for p in snap["points"]}) == 7       # the graphic's point is never read


def test_a_runtime_walk_with_one_failed_call_keeps_every_node_and_says_incomplete():
    snap = runtime_walk(running(Flaky(fail={4})))
    validate_snapshot(json.loads(json.dumps(snap)), source_code="ebo-fake")
    assert sorted(a["external_id"] for a in snap["assets"]) == sorted(ALL_NODES) and not snap["complete"]
    assert "listing_failed" in {i["code"] for i in snap["blocking_issues"]}


def test_a_cursor_lost_in_the_middle_of_a_runtime_walk_gives_an_error_not_a_tree():
    instance = running(FakeEws(wide_tree(500)))
    conn = instance._connector
    real = conn.discover_nodes

    def restarting(*, cursor=None, limit=100):
        if cursor is not None:
            conn._discoverer = disc.Discoverer(conn._client, conn._config)     # the in-memory queue is gone
        return real(cursor=cursor, limit=limit)

    conn.discover_nodes = restarting
    with pytest.raises(DiscoveryError) as caught:
        runtime_walk(instance)
    assert caught.value.code == "SOURCE_ERROR"
