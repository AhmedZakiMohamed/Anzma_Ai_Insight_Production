"""Slice 2b.4: the bounded, read-only discovery walk, with a FAKE connector that declares discovery.raw_tree (and discovery.points)."""
import threading

import pytest

from connectors.runtime import discovery
from connectors.runtime.config import ConfigurationError, InMemorySecretStore, InstanceConfig, validate_instance_config
from connectors.runtime.discovery import Discoverer, DiscoveryError
from connectors.runtime.instance_files import parse_instance_file
from connectors.runtime.lifecycle import Instance
from connectors.runtime.registry import AdapterRegistration
from connectors.sdk import ErrorCategory, Page
from connectors.sdk.contracts import ExternalPoint
from connectors.sdk.inventory_v12 import ExternalNode, parse_snapshot
from tests.fixtures.runtime_stubs import StubConnector, descriptor, failure, manifest, stub_registration
from tests.fixtures.service_support import registry_of

CANARY = "canary-vendor-text-7731"
CAPS = ("events.history", "discovery.raw_tree", "discovery.points")


class Clock:
    def __init__(self):
        self.now, self.sleeps = 1000.0, []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


def node(i, holds=True, parent=None):
    return ExternalNode(f"n{i}", "device", f"name-{i}", parent, None, None, holds_points=holds)


class FakeTree(StubConnector):
    """Pages of 2 nodes. ``errors`` maps a call label ('nodes', 'points') to a list of exceptions raised first; ``on_call`` runs per call."""

    def __init__(self, nodes, points_per_node=1, errors=None, on_call=None):
        super().__init__("fake.tree", {}, {})
        self.nodes, self.points_per_node, self.errors, self.on_call, self.calls_made = nodes, points_per_node, errors or {}, on_call, []

    def _enter(self, label):
        self.calls_made.append(label)
        if self.on_call:
            self.on_call(label)
        if self.errors.get(label):
            raise self.errors[label].pop(0)

    def discover_nodes(self, *, cursor=None, limit=100):
        self._enter("nodes")
        start = int(cursor or 0)
        chunk = tuple(self.nodes[start:start + 2])
        return Page(chunk, str(start + 2) if start + 2 < len(self.nodes) else None, True)

    def discover_points(self, asset_external_id, *, cursor=None, limit=100):
        self._enter("points")
        return Page(tuple(ExternalPoint(f"{asset_external_id}.p{k}", asset_external_id, "analog") for k in range(self.points_per_node)), None, True)


def make_instance(connector, *, caps=CAPS, source_code="site-a-bms", simulator=False, start=True):
    reg = AdapterRegistration(manifest("fake.tree"), descriptor("fake.tree", capabilities=caps), lambda settings, secrets: connector)
    config = InstanceConfig("site-a", "fake.tree", {"endpoint": "https://vendor.example/api"}, {"key": "stub-key"},
                            source_code=source_code, simulator=simulator)
    instance = Instance(config, reg, InMemorySecretStore({"stub-key": "x" * 12}))
    if start:
        instance.start()
    return instance


def run(instance, clock=None, seconds=600):
    clock = clock or Clock()
    return Discoverer(seconds, clock=clock, sleep=clock.sleep).discover(instance), clock


def refused(instance, discoverer=None):
    clock = Clock()
    with pytest.raises(DiscoveryError) as caught:
        (discoverer or Discoverer(600, clock=clock, sleep=clock.sleep)).discover(instance)
    return caught.value


def test_a_multi_page_walk_gives_a_valid_complete_snapshot_with_fixed_fields_and_paced_calls():
    tree = FakeTree([node(1), node(2, parent="n1"), node(3, holds=False)])
    snap, clock = run(make_instance(tree))
    parsed = parse_snapshot(snap)                          # the SDK parser re-checks the hash and every rule
    assert (snap["complete"], snap["blocking_issues"], snap["contract_version"]) == (True, [], "inventory/1.2")
    assert (snap["source_code"], snap["connector_id"], snap["connector_version"], snap["scope"]) == ("site-a-bms", "fake.tree", "0.1.0", "local_server")
    assert (snap["evidence_origin"], snap["coverage"], snap["evidence_digest"]) == ("live_customer_site", {"local": "complete", "site": "not_assessed"}, None)
    assert len(parsed.assets) == 3 and len(parsed.points) == 2 and tree.calls_made.count("nodes") == 2
    assert len(clock.sleeps) == len(tree.calls_made) - 1 and all(s >= discovery.PAUSE_SECONDS - 1e-9 for s in clock.sleeps)


def test_a_supported_empty_tree_is_a_valid_empty_snapshot_and_an_unsupported_adapter_is_refused():
    snap, _ = run(make_instance(FakeTree([])))
    assert snap["assets"] == [] and snap["complete"] is True
    assert refused(make_instance(FakeTree([]), caps=("events.history",))).code == "CAPABILITY_MISSING"


def test_a_failed_page_or_point_list_is_counted_and_the_snapshot_says_incomplete():
    errors = {"nodes": [failure(ErrorCategory.CONNECTION, CANARY)], "points": [failure(ErrorCategory.TIMEOUT, CANARY)]}
    snap, _ = run(make_instance(FakeTree([node(1), node(2), node(3)], errors=errors)))
    assert snap["complete"] is False and snap["coverage"]["local"] == "incomplete"
    assert snap["blocking_issues"] == [{"kind": "incomplete_reason", "code": "listing_failed", "count": 2}]
    assert len(snap["assets"]) == 3 and len(snap["points"]) == 2        # the failed page was read again; the failed node has no points
    parse_snapshot(snap)


def test_an_adapter_page_that_says_it_is_incomplete_makes_the_snapshot_incomplete():
    tree = FakeTree([node(1)])
    tree.discover_nodes = lambda **kw: Page((node(1),), None, False)
    snap, _ = run(make_instance(tree))
    assert snap["blocking_issues"] == [{"kind": "incomplete_reason", "code": "source_incomplete", "count": 1}]


def test_without_discovery_points_the_snapshot_is_incomplete_with_points_not_listed():
    snap, _ = run(make_instance(FakeTree([node(1), node(2), node(3, holds=False)]), caps=("events.history", "discovery.raw_tree")))
    assert snap["points"] == [] and snap["complete"] is False
    assert snap["blocking_issues"] == [{"kind": "incomplete_reason", "code": "points_not_listed", "count": 2}]


@pytest.mark.parametrize("category,code,calls", [(ErrorCategory.CONNECTION, "SOURCE_UNREACHABLE", 3), (ErrorCategory.RATE_LIMITED, "SOURCE_UNREACHABLE", 3),
                                                 (ErrorCategory.PROTOCOL, "SOURCE_ERROR", 3), (ErrorCategory.AUTHENTICATION, "SOURCE_AUTH_FAILED", 1),
                                                 (ErrorCategory.AUTHORIZATION, "SOURCE_AUTH_FAILED", 1)])
def test_three_failures_in_a_row_or_one_authentication_failure_fail_the_walk_with_a_fixed_code(category, code, calls):
    tree = FakeTree([node(1)], errors={"nodes": [failure(category, CANARY)] * 5})
    error = refused(make_instance(tree))
    assert (error.code, len(tree.calls_made)) == (code, calls) and CANARY not in error.message and CANARY not in repr(error.__dict__)


def test_an_adapter_that_breaks_its_contract_is_a_fixed_source_error():
    tree = FakeTree([node(1)])
    tree.discover_nodes = lambda **kw: "not a page " + CANARY
    error = refused(make_instance(tree))
    assert error.code == "SOURCE_ERROR" and CANARY not in error.message


def test_node_and_point_caps_refuse_the_walk_with_no_snapshot(monkeypatch):
    monkeypatch.setattr(discovery, "MAX_NODES", 3)
    assert refused(make_instance(FakeTree([node(i) for i in range(4)]))).code == "DISCOVERY_TOO_LARGE"
    monkeypatch.setattr(discovery, "MAX_NODES", 50_000)
    monkeypatch.setattr(discovery, "MAX_POINTS", 2)
    assert refused(make_instance(FakeTree([node(1), node(2)], points_per_node=2))).code == "DISCOVERY_TOO_LARGE"


def test_the_walk_time_limit_gives_504_and_no_partial_snapshot():
    clock = Clock()
    tree = FakeTree([node(i) for i in range(10)], on_call=lambda label: setattr(clock, "now", clock.now + 400))
    error = refused(make_instance(tree), Discoverer(600, clock=clock, sleep=clock.sleep))
    assert error.code == "DISCOVERY_TIMEOUT" and error.status == 504


def test_the_minimum_gap_is_measured_from_the_end_of_the_last_walk_whatever_its_outcome():
    clock = Clock()
    walker = Discoverer(600, clock=clock, sleep=clock.sleep)
    tree = FakeTree([node(1)], errors={"nodes": [failure(ErrorCategory.AUTHENTICATION, "x")]})
    instance = make_instance(tree)
    assert refused(instance, walker).code == "SOURCE_AUTH_FAILED"          # a failed walk starts the gap too
    clock.now += 599
    error = refused(instance, walker)
    assert (error.code, error.status, error.retry_after) == ("DISCOVERY_TOO_SOON", 429, 1)
    clock.now += 1
    assert walker.discover(instance)["assets"]


def test_only_one_walk_runs_at_a_time_across_instances_and_the_gap_is_at_least_the_walk_limit():
    gate, inside = threading.Event(), threading.Event()
    slow = make_instance(FakeTree([node(1)], on_call=lambda label: (inside.set(), gate.wait(5))))
    other = make_instance(FakeTree([node(2)]))
    other.config = InstanceConfig("site-b", "fake.tree", other.config.settings, other.config.secret_refs, source_code="site-b-bms")
    walker = Discoverer(600)
    thread = threading.Thread(target=lambda: walker.discover(slow))
    thread.start()
    assert inside.wait(5)
    second = refused(other, walker)
    gate.set()
    thread.join(5)
    assert second.code == "DISCOVERY_RUNNING"
    same = make_instance(FakeTree([node(1)]))
    clock2 = Clock()
    w2 = Discoverer(1800, clock=clock2, sleep=clock2.sleep)
    w2.discover(same)
    clock2.now += 1799
    assert refused(same, w2).code == "DISCOVERY_TOO_SOON"
    clock2.now += 1
    assert w2.discover(same)["assets"]


def test_a_refusal_before_the_walk_starts_does_not_start_the_gap():
    clock = Clock()
    walker = Discoverer(600, clock=clock, sleep=clock.sleep)
    instance = make_instance(FakeTree([node(1)]), start=False)
    assert refused(instance, walker).code == "INSTANCE_NOT_READY"
    instance.start()
    assert walker.discover(instance)["assets"]


def test_not_ready_busy_and_running_are_separate_conflicts():
    assert refused(make_instance(FakeTree([node(1)]), source_code="")).code == "INSTANCE_NOT_READY"
    busy = make_instance(FakeTree([node(1)]))
    busy._busy = True                                                    # the instance's own scheduled run is in flight
    assert refused(busy).code == "INSTANCE_BUSY"
    gate, inside = threading.Event(), threading.Event()
    tree = FakeTree([node(1)], on_call=lambda label: (inside.set(), gate.wait(5)))
    instance = make_instance(tree)
    walker = Discoverer(600)
    result = []
    thread = threading.Thread(target=lambda: result.append(walker.discover(instance)))
    thread.start()
    assert inside.wait(5)
    second = refused(instance, walker)
    gate.set()
    thread.join(5)
    assert second.code == "DISCOVERY_RUNNING" and second.message == "A walk of this instance is already in progress." and result


def test_stopping_the_instance_ends_the_walk_with_not_ready():
    instance = make_instance(FakeTree([node(i) for i in range(6)], on_call=lambda label: None))
    instance._connector.on_call = lambda label: instance.stop(timeout=0.0)
    assert refused(instance).code == "INSTANCE_NOT_READY"


def test_a_simulator_instance_never_states_live_customer_site():
    snap, _ = run(make_instance(FakeTree([node(1)]), simulator=True))
    assert snap["evidence_origin"] == "lab_restored_backup"


def test_the_walk_writes_no_file(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    run(make_instance(FakeTree([node(1)])))
    assert list(tmp_path.iterdir()) == []


def test_instance_file_fields_source_code_and_simulator_are_validated():
    registry = registry_of(stub_registration())
    doc = (b'{"format":"anzma-instance/1","instance_id":"site-a","adapter_id":"stub.one","settings":{"endpoint":"https://v.example"},'
           b'"secret_refs":{"key":"stub-key"},"source_code":"site-a-bms","simulator":true}')
    config = parse_instance_file(doc, "site-a", registry)
    assert (config.source_code, config.simulator) == ("site-a-bms", True)
    for bad in (b'"source_code":"bad code!"', b'"simulator":"yes"'):
        with pytest.raises(ConfigurationError):
            parse_instance_file(doc.replace(b'"source_code":"site-a-bms","simulator":true', bad), "site-a", registry)


def _walked(nodes):
    return run(make_instance(FakeTree(nodes)))[0]


def test_a_connector_that_labels_its_nodes_is_sent_as_inventory_1_3():
    from connectors.sdk import LabelledNode, parse_snapshot as parse
    body = _walked([LabelledNode("n1", "stat", "T", role="device", system="BMS", holds_points=True)])
    assert body["contract_version"] == "inventory/1.3" and parse(body).assets[0].system == "BMS"


def test_a_connector_that_does_not_label_stays_on_1_2():
    assert _walked([node(1)])["contract_version"] == "inventory/1.2"


def test_labelling_only_some_nodes_is_a_broken_adapter():
    from connectors.sdk import LabelledNode
    with pytest.raises(DiscoveryError) as e:
        _walked([node(1), LabelledNode("n2", "stat", "T", role="device", holds_points=True)])
    assert e.value.code == "SOURCE_ERROR"
