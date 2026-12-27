"""MQTT discovery from an installer-stated topic layout, against the in-process broker simulator."""
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from connectors.mqtt import codec
from connectors.mqtt.config import MqttConfig
from connectors.mqtt.connector import MqttConnector
from connectors.mqtt.registration import registration
from connectors.mqtt.simulator import MqttSimulator
from connectors.runtime.discovery import Discoverer, DiscoveryError
from connectors.sdk import ConnectorFailure, ErrorCategory
from connectors.sdk.conformance import assert_conforms

PW = "s3cret-pw"
LAYOUT = "site/{floor_number}/{room}/{system}/{device}/{point}"
BASE = {"broker": "127.0.0.1:1", "username": "anzma", "tls": False, "allow_cleartext": True}
SIM_PACKETS = {codec.CONNECT, codec.SUBSCRIBE, codec.DISCONNECT}


@pytest.fixture
def make():
    started = []

    def _make(topics=(), layout=LAYOUT, **sim_kw):
        sim = MqttSimulator(retained={t: b"SECRET-PAYLOAD" for t in topics}, **sim_kw).start()
        started.append(sim)
        settings = {**BASE, "broker": sim.address, "discover_seconds": 1}
        if layout:
            settings["topic_layout"] = layout
        return sim, MqttConnector(MqttConfig.from_settings(settings), PW)

    yield _make
    for sim in started:
        sim.stop()


def walk(connector):
    """All nodes by id, and each node's points."""
    nodes, cursor = [], None
    while True:
        page = connector.discover_nodes(cursor=cursor, limit=2)
        assert page.complete is False
        nodes += page.items
        cursor = page.next_cursor
        if cursor is None:
            break
    points = {n.external_id: connector.discover_points(n.external_id).items for n in nodes if n.holds_points}
    return {n.external_id: n for n in nodes}, points


def labels(n):
    return (n.role, n.name, n.parent_external_id, n.number, n.system, n.category, n.safety, n.vendor)


def test_labels_are_exactly_what_the_layout_states(make):
    sim, c = make(["site/L03/r1/HVAC/ahu1/temp", "site/L03/r1/HVAC/ahu1/fan", "other/L03/r1/HVAC/ahu9/temp", "site/L03/short"])
    nodes, points = walk(c)
    assert {i: labels(n) for i, n in nodes.items()} == {
        "mqtt:site/L03": ("floor", "L03", None, "L03", None, None, None, None),                    # copied, never parsed into 3
        "mqtt:site/L03/r1": ("room", "r1", "mqtt:site/L03", None, None, None, None, None),
        "mqtt:site/L03/r1/HVAC/ahu1": ("device", "ahu1", "mqtt:site/L03/r1", None, "HVAC", None, None, None)}
    got = points["mqtt:site/L03/r1/HVAC/ahu1"]
    assert [(p.external_id, p.name, p.asset_external_id) for p in got] == [
        ("mqtt:site/L03/r1/HVAC/ahu1/fan", "fan", "mqtt:site/L03/r1/HVAC/ahu1"),
        ("mqtt:site/L03/r1/HVAC/ahu1/temp", "temp", "mqtt:site/L03/r1/HVAC/ahu1")]
    assert "SECRET" not in repr((nodes, points))
    assert set(sim.received_types) <= SIM_PACKETS                                                   # no PUBLISH
    assert sim.seen_client_ids[0].endswith("-d")


def test_names_without_numbers_and_missing_levels_stay_empty(make):
    _sim, c = make(["Tower/Ground/pump/flow"], layout="{building}/{floor}/{device}/{point}")
    nodes, _points = walk(c)
    assert {i: labels(n) for i, n in nodes.items()} == {
        "mqtt:Tower": ("building", "Tower", None, None, None, None, None, None),
        "mqtt:Tower/Ground": ("floor", "Ground", "mqtt:Tower", None, None, None, None, None),
        "mqtt:Tower/Ground/pump": ("device", "pump", "mqtt:Tower/Ground", None, None, None, None, None)}


def test_a_system_level_above_the_floor_does_not_split_the_floor(make):
    _sim, c = make(["s/HVAC/3/ahu/t", "s/CCTV/3/cam/t"], layout="s/{system}/{floor_number}/{device}/{point}")
    nodes, _points = walk(c)
    assert sorted((n.role, n.external_id, n.system) for n in nodes.values()) == [
        ("device", "mqtt:s/CCTV/3/cam", "CCTV"), ("device", "mqtt:s/HVAC/3/ahu", "HVAC"), ("floor", "mqtt:s/+/3", None)]


def test_long_unprintable_and_empty_topics_are_skipped_not_repaired(make):
    good = "s/d/p"
    _sim, c = make([good, "s/" + "x" * 130 + "/p", "s/" + "y" * 400 + "/p", "s/a\x01b/p", "s//p", "s/  /p", "s/d/\u200b"],
                   layout="s/{device}/{point}")
    nodes, points = walk(c)
    assert list(nodes) == ["mqtt:s/d"] and [p.external_id for p in points["mqtt:s/d"]] == ["mqtt:" + good]


@pytest.mark.parametrize("bad", [
    "", "#", "site/#", "site/+/{device}/{point}", "{device}/{point}", "site/{device}", "site/{point}", "site/{point}/{device}",
    "site/{point}/x", "site/{device}/{point}/x", "site/{device}/{device}/{point}", "site/{floor}/{floor_number}/{device}/{point}",
    "site/{room}/{floor}/{device}/{point}", "site/{device}/{system}/{point}", "site/{zone}/{device}/{point}",
    "site/x{floor}/{device}/{point}", "site//{device}/{point}", "site/a\x01/{device}/{point}", 7, "s/" + "x" * 300 + "/{device}/{point}"])
def test_a_bad_layout_is_refused_when_the_instance_is_validated(bad):
    with pytest.raises(ValueError):
        registration().validate_settings({**BASE, "topic_layout": bad})


@pytest.mark.parametrize("seconds", [0, 301, "soon"])
def test_the_window_is_bounded(seconds):
    with pytest.raises(ValueError):
        MqttConfig.from_settings({**BASE, "discover_seconds": seconds})


def test_defaults_and_three_levels_without_a_literal_are_accepted():
    config = MqttConfig.from_settings({**BASE, "topic_layout": "{system}/{device}/{point}"})
    assert config.discover_seconds == 60 and config.topic_layout.filter == "+/+/+"


@pytest.mark.parametrize("kw,category", [
    ({"suback_refuse": ("site/+/+/+/+/+",)}, ErrorCategory.AUTHORIZATION),
    ({"password": "other-pw"}, ErrorCategory.AUTHENTICATION),
    ({"close_after_messages": True}, ErrorCategory.CONNECTION),
    ({"silent": True}, ErrorCategory.TIMEOUT)])
def test_a_failed_listing_is_an_error_never_an_empty_tree(make, kw, category):
    _sim, c = make(["site/1/r/s/d/p"], **kw)
    with pytest.raises(ConnectorFailure) as failure:
        c.discover_nodes()
    assert failure.value.category is category
    assert PW not in str(failure.value) and "site/" not in str(failure.value)


def test_without_a_layout_nothing_is_subscribed(make):
    sim, c = make(["a/b/c"], layout=None)
    with pytest.raises(ConnectorFailure, match="topic_layout"):
        c.discover_nodes()
    assert sim.connections == 0


def test_the_runtime_answers_capability_missing_without_a_layout(make):
    """Not SOURCE_ERROR: Core retries that, and no retry can set a layout."""
    sim, c = make(["a/b/c"], layout=None)
    instance = SimpleNamespace(registration=registration(), discovering=lambda: nullcontext((c, lambda: False)),
                               config=SimpleNamespace(source_code="mqtt-1", instance_id="m1", simulator=False))
    with pytest.raises(DiscoveryError) as refused:
        Discoverer(sleep=lambda _s: None).discover(instance)
    assert (refused.value.code, refused.value.status, sim.connections) == ("CAPABILITY_MISSING", 422, 0)


def test_a_quiet_broker_is_an_empty_incomplete_page(make):
    _sim, c = make([])
    page = c.discover_nodes()
    assert page.items == () and page.next_cursor is None and page.complete is False


def test_the_topic_cap_cuts_the_list_and_says_so(make, monkeypatch, caplog):
    monkeypatch.setattr("connectors.mqtt.connector.MAX_DISCOVER_TOPICS", 2)
    _sim, c = make(["s/a/p", "s/b/p", "s/c/p"], layout="s/{device}/{point}")
    assert len(walk(c)[0]) == 2
    assert "topic limit" in caplog.text and "s/" not in caplog.text


def test_the_runtime_snapshot_says_incomplete(make):
    _sim, c = make(["site/3/r1/HVAC/ahu1/temp"])
    instance = SimpleNamespace(registration=registration(), discovering=lambda: nullcontext((c, lambda: False)),
                               config=SimpleNamespace(source_code="mqtt-1", instance_id="m1", simulator=False))
    snapshot = Discoverer(sleep=lambda _s: None).discover(instance)
    assert snapshot["contract_version"] == "inventory/1.3" and snapshot["complete"] is False
    assert {i["code"] for i in snapshot["blocking_issues"]} == {"source_incomplete"}
    assert len(snapshot["assets"]) == 3 and len(snapshot["points"]) == 1


def test_the_connector_still_conforms(make):
    _sim, c = make(["site/3/r1/HVAC/ahu1/temp"])
    assert_conforms(c, c.manifest, registration().descriptor, secrets=[PW], probes={
        "discovery.raw_tree": c.discover_nodes, "discovery.points": lambda: c.discover_points("mqtt:site/3/r1/HVAC/ahu1"),
        "telemetry.current": lambda: c.read_current(("mqtt:site/3/r1/HVAC/ahu1/temp",))})
