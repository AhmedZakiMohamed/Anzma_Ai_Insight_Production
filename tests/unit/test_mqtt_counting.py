"""MQTT message counting (F6): superseded, unsolicited and partially received messages are counted, reported, and never double counted.

Delivery is unchanged: the latest message per mapped topic wins. Counting is informational (``notes``) except a half-received packet at the
window end, which is a problem (data may be missing). Units: ``no_message`` counts POINTS; every other counter here counts MESSAGES.
Simulator only: no real broker.
"""
import json
from datetime import datetime, timedelta, timezone

import pytest

from connectors.mqtt import codec, connector as mc
from connectors.mqtt.config import MqttConfig
from connectors.mqtt.simulator import MqttSimulator, publish_packet
from connectors.sdk import ConnectorFailure, ErrorCategory
from tests.fixtures.runtime_stubs import T0
from tests.unit.test_mqtt_runtime_flow import AHU, FakeCore, mapping_doc, payload, point, run, world  # noqa: F401  (world is a fixture)

NOON = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
PW = "s3cret-pw"


def msg(value, ts="2026-12-14T11:59:30Z", state="ok"):
    return json.dumps({"value": value, "timestamp": ts, "state": state}).encode()


def conn(sim, **kw):
    cfg = {"broker": sim.address, "username": "anzma", "tls": False, "allow_cleartext": True, "listen_seconds": 1.0, "timeout_seconds": 1.0, **kw}
    return mc.MqttConnector(MqttConfig.from_settings(cfg, instance_id="count-test"), PW)


@pytest.fixture
def make():
    made = []

    def _make(**kw):
        sim = MqttSimulator(**kw).start()
        made.append(sim)
        return sim
    yield _make
    for s in made:
        s.stop()


def collect(sim, topics, **kw):
    c = conn(sim, **kw)
    return c._client.collect(tuple(topics))


# NOTE on arrival order: the window ends as soon as every mapped topic has answered, so a message is only read (and so only counted) if it arrives
# before the LAST needed topic does. The scenarios below therefore send the extra messages first, ahead of s/b's single message.
def two_topics(make, a_messages, **kw):
    return make(burst={"s/a": a_messages, "s/b": [msg(2)]}, **kw)


# ----------------------------------------------------------------------------------------------------------- superseded
def test_superseded_messages_are_counted_and_the_latest_still_wins(make):
    sim = two_topics(make, [msg(1), msg(2), msg(3)])
    got = collect(sim, ["s/a", "s/b"])
    assert got.received == 4 and got.superseded == 2 and got.ignored == 0 and len(got.messages) == 2
    r = conn(sim).read_points(("mqtt:s/a", "mqtt:s/b"), NOON)
    assert {x.point_id: x.value for x in r.readings} == {"mqtt:s/a": 3, "mqtt:s/b": 2}      # delivery semantics unchanged: latest wins
    assert r.notes == {"superseded_messages": 2} and not r.failed                             # informational: not a problem


def test_only_the_final_message_per_topic_is_parsed_so_nothing_is_counted_twice(make):
    sim = two_topics(make, [b"not json", msg(5)])                                 # the superseded one is invalid: it is superseded, not "invalid"
    r = conn(sim).read_points(("mqtt:s/a", "mqtt:s/b"), NOON)
    assert r.notes == {"superseded_messages": 1} and not r.failed and {x.point_id: x.value for x in r.readings}["mqtt:s/a"] == 5


def test_messages_that_arrive_after_every_topic_has_answered_are_not_read_and_not_counted(make):
    sim = make(retained={"s/a": msg(1), "s/b": msg(2)}, burst={"s/b": [msg(99)]}, extra={"x/y": msg(9)})
    got = collect(sim, ["s/a", "s/b"])
    assert got.received == 2 and got.superseded == 0 and got.ignored == 0                   # the window closed first: a current-value poll, by design


# ------------------------------------------------------------------------------------------------------------ unsolicited
def test_unsolicited_messages_are_counted_ignored_and_reported(make):
    sim = make(retained={"s/a": msg(1), "s/b": msg(2)}, extra={"x/a": msg(9), "x/b": msg(9), "x/c": msg(9)}, extra_first=True)
    got = collect(sim, ["s/a", "s/b"])
    assert got.ignored == 3 and got.received == 5 and set(got.messages) == {"s/a", "s/b"}
    r = conn(sim).read_points(("mqtt:s/a", "mqtt:s/b"), NOON)
    assert r.notes == {"unsolicited_messages": 3} and sorted(x.value for x in r.readings) == [1, 2]


def test_unsolicited_messages_do_not_use_up_the_cap_of_the_mapped_topics(make):
    extra = {f"x/{i}": msg(9) for i in range(3)}
    sim = make(retained={"s/a": msg(1), "s/b": msg(2)}, extra=extra, extra_first=True)
    r = conn(sim, max_messages=4).read_points(("mqtt:s/a", "mqtt:s/b"), NOON)    # old behaviour: 3 unsolicited + s/a reached the cap before s/b arrived
    assert sorted(x.value for x in r.readings) == [1, 2] and r.truncated is False and r.notes == {"unsolicited_messages": 3}


def test_a_flood_of_unsolicited_messages_still_ends_the_window_and_is_reported_as_truncated(make):
    extra = {f"x/{i}": msg(9) for i in range(30)}
    sim = make(retained={"s/a": msg(1)}, extra=extra, extra_first=True)
    got = collect(sim, ["s/a"], max_messages=5)
    assert got.truncated is True and got.ignored == 5                                # bounded: stops after max_messages unsolicited messages


def test_the_cap_still_applies_to_mapped_messages(make):
    sim = make(retained={"s/a": msg(1), "s/b": msg(2)})
    r = conn(sim, max_messages=1).read_points(("mqtt:s/a", "mqtt:s/b"), NOON)
    assert r.truncated is True and len(r.readings) == 1


# ------------------------------------------------------------------------------------------------------ the invariant
@pytest.mark.parametrize("bursts", [0, 1, 3])
@pytest.mark.parametrize("extras", [0, 2])
def test_every_received_message_is_counted_exactly_once(make, bursts, extras):
    sim = two_topics(make, [msg(1)] + [msg(10 + i) for i in range(bursts)], extra={f"x/{i}": msg(9) for i in range(extras)}, extra_first=True)
    got = collect(sim, ["s/a", "s/b"])
    assert got.received == len(got.messages) + got.superseded + got.ignored
    assert got.superseded == bursts and got.ignored == extras and len(got.messages) == 2


# --------------------------------------------------------------------------------------------- partially received packets
def _half_packet():
    full = publish_packet("s/big", msg(7), False)
    return full[: len(full) // 2]


def test_a_half_received_packet_at_the_window_end_is_counted_as_a_problem(make):
    sim = make(retained={"s/t": msg(1)}, tail=_half_packet())
    r = conn(sim, listen_seconds=0.6).read_points(("mqtt:s/t", "mqtt:s/big"), NOON)          # s/big never completes before the window closes
    assert dict(r.failed) == {"partial_message_at_deadline": 1, "no_message": 1}               # 1 message cut off; 1 point (s/big) silent
    assert [x.value for x in r.readings] == [1]


def test_a_trailing_packet_that_is_never_read_is_not_a_partial_message(make):
    sim = make(retained={"s/t": msg(1)}, tail=_half_packet())
    r = conn(sim, listen_seconds=3.0).read_points(("mqtt:s/t",), NOON)                       # every topic answered: the window ends early
    assert not r.failed and r.truncated is False


def test_a_window_with_no_partial_packet_reports_none(make):
    sim = make(retained={"s/t": msg(1)})
    r = conn(sim, listen_seconds=0.6).read_points(("mqtt:s/t", "mqtt:s/silent"), NOON)
    assert dict(r.failed) == {"no_message": 1}


# --------------------------------------------------------------------------------------- connection lost mid-window
def test_a_connection_lost_mid_window_still_fails_the_whole_poll_and_says_what_was_lost(make):
    sim = make(retained={"s/a": msg(1), "s/b": msg(2)}, close_after_messages=True)
    with pytest.raises(ConnectorFailure) as e:
        conn(sim, listen_seconds=2.0).read_points(("mqtt:s/a", "mqtt:s/b", "mqtt:s/c"), NOON)
    assert e.value.category is ErrorCategory.CONNECTION and e.value.retryable is True            # unchanged: an outage is an outage
    assert "after 2 message(s) covering 2 of 3 topic(s)" in e.value.message and "none were delivered" in e.value.message


def test_failures_before_the_subscription_are_not_decorated(make):
    sim = make(connack_code=4)
    with pytest.raises(ConnectorFailure) as e:
        conn(sim).read_points(("mqtt:s/t",), NOON)
    assert e.value.category is ErrorCategory.AUTHENTICATION and "message(s)" not in e.value.message


# --------------------------------------------------------------------------------------------- through the runtime
def test_notes_reach_the_run_detail_without_making_the_run_incomplete(world):  # noqa: F811
    world.sim.burst = {"s/a": [payload(22.0), payload(23.0)], "s/b": [payload(5.0)]}
    world.sim.extra, world.sim.extra_first = {"x/y": payload(1.0)}, True
    pts = [point("s/a", "ahu-1", "temperature", "C", "identity_C"), point("s/b", "ahu-2", "temperature", "C", "identity_C")]
    world.add("mq-ahu", world.sim, mapping_path=world.write("a.json", mapping_doc("mq-ahu", pts)))
    world.start("mq-ahu")
    result = run(world, T0)[0]
    assert result["ok"] is True and result["complete"] is True                              # notes are not problems
    assert "problems={}" in result["detail"] and "'superseded_messages': 1" in result["detail"] and "'unsolicited_messages': 1" in result["detail"]
    assert {r["asset"]["external_id"]: r["value"] for r in FakeCore.batches[0]["records"]} == {"ahu-1": 23.0, "ahu-2": 5.0}   # latest value delivered


def test_a_partial_message_makes_the_run_incomplete_and_is_named(world):  # noqa: F811
    world.sim.tail = _half_packet()
    pts = AHU[:1] + [point("s/big", "ahu-big", "temperature", "C", "identity_C")]
    world.add("mq-ahu", world.sim, mapping_path=world.write("a.json", mapping_doc("mq-ahu", pts)), listen_seconds=0.6)
    world.start("mq-ahu")
    result = run(world, T0)[0]
    assert result["ok"] is True and result["complete"] is False and "'partial_message_at_deadline': 1" in result["detail"]


def test_a_mid_window_drop_is_visible_in_the_instance_status(world):  # noqa: F811
    pts = AHU[:1] + [point("site/ahu1/silent", "ahu-s", "temperature", "C", "identity_C")]
    world.add("mq-ahu", world.sim, mapping_path=world.write("a.json", mapping_doc("mq-ahu", pts)), listen_seconds=2.0)
    world.start("mq-ahu")                                                                    # the start-up connection test never subscribes
    world.sim.close_after_messages = True
    outcome = run(world, T0 + timedelta(seconds=1))[0]
    status = world.status("mq-ahu")
    assert outcome["ok"] is False and status["state"] == "RUNNING" and status["consecutive_failures"] == 1
    assert "covering" in status["last_error"]["message"] and "none were delivered" in status["last_error"]["message"]
    assert FakeCore.batches == []                                                            # nothing was sent from a poll that failed


# ------------------------------------------------------------------ partial-packet rule, deterministic (scripted transport, no TCP timing)
class ScriptedTransport:
    """Hands the client a fixed packet script, then reports ``pending`` buffered bytes of an incomplete packet and times out."""

    def __init__(self, packets, pending):
        self._packets, self._pending = list(packets), pending

    def connect(self, timeout): ...
    def send(self, data): ...
    def close(self): ...
    def pending_bytes(self): return self._pending

    def recv_packet(self, deadline):
        import time
        from connectors.mqtt.transport import TransportTimeout
        if self._packets:
            return self._packets.pop(0)
        time.sleep(max(0.0, min(0.05, deadline - time.monotonic())))
        raise TransportTimeout("script exhausted")


def _scripted_client(packets, pending, listen=0.3):
    from connectors.mqtt.client import MqttClient
    return MqttClient(lambda: ScriptedTransport(packets, pending), "u", "p", client_id="c", timeout=1.0, listen_seconds=listen, max_messages=100)


def _script(*topics):
    pub = lambda t: (codec.PUBLISH, 0, len(t).to_bytes(2, "big") + t.encode() + msg(1))
    return [(codec.CONNACK, 0, b"\x00\x00"), (codec.SUBACK, 0, b"\x00\x01" + b"\x00" * 2)] + [pub(t) for t in topics]


def test_a_partial_packet_is_flagged_only_when_the_window_ran_to_its_end():
    got = _scripted_client(_script("s/a"), pending=7).collect(("s/a", "s/b"))            # s/b never answers: the window runs out with 7 bytes held
    assert got.partial_at_deadline is True and set(got.messages) == {"s/a"}


def test_unread_bytes_after_an_early_finish_are_not_a_partial_message():
    got = _scripted_client(_script("s/a", "s/b"), pending=7).collect(("s/a", "s/b"))     # everything answered: the loop ends early with bytes buffered
    assert got.partial_at_deadline is False and set(got.messages) == {"s/a", "s/b"}


def test_no_buffered_bytes_means_no_partial_message_even_when_the_window_runs_out():
    got = _scripted_client(_script("s/a"), pending=0).collect(("s/a", "s/b"))
    assert got.partial_at_deadline is False


def test_a_transport_without_pending_bytes_reports_no_partial_message():
    from connectors.mqtt.client import MqttClient
    client = MqttClient(lambda: type("T", (), {"connect": lambda s, t: None, "send": lambda s, d: None, "close": lambda s: None,
                                              "recv_packet": ScriptedTransport(_script("s/a"), 0).recv_packet})(), "u", "p",
                        client_id="c", timeout=1.0, listen_seconds=0.2, max_messages=100)
    assert client.collect(("s/a", "s/b")).partial_at_deadline is False
