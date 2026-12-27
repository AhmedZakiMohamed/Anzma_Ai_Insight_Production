"""MQTT adapter against the deterministic loopback broker simulator: codec, payload convention, config, reads, failures, security."""
import json
import socket
import threading
import time
from datetime import datetime, timezone

import pytest

from connectors.mqtt import codec
from connectors.mqtt import connector as mc
from connectors.mqtt.client import MqttClient
from connectors.mqtt.config import MqttConfig
from connectors.mqtt.payload import PayloadError, parse_payload
from connectors.mqtt.simulator import MqttSimulator, publish_packet
from connectors.mqtt.transport import TcpTransport, parse_broker
from connectors.sdk import ConnectorFailure, ErrorCategory, TelemetryReading, load_descriptor
from connectors.sdk.conformance import assert_conforms

NOON = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
PW = "s3cret-pw"


def msg(value=21.5, ts="2026-12-14T11:59:30Z", state="ok", **extra):
    doc = {"value": value, "timestamp": ts, "state": state, **extra}
    return json.dumps({k: v for k, v in doc.items() if v is not None}).encode()


def site():
    return MqttSimulator(retained={"site/ahu1/temp": msg(21.5), "site/ahu1/hum": msg(48, state="ok"), "site/ahu1/fan": msg(1.5, state="fault")}).start()


@pytest.fixture
def broker():
    s = site()
    yield s
    s.stop()


def conn(sim, password=PW, **kw):
    cfg = MqttConfig.from_settings({"broker": sim.address, "username": "anzma", "tls": False, "allow_cleartext": True,
                                    "listen_seconds": 1.0, "timeout_seconds": 1.0, **kw})
    return mc.MqttConnector(cfg, password)


# ---- codec
def test_known_bytes_and_remaining_length():
    assert codec.encode_subscribe(1, ("a/b",)) == bytes([0x82, 8, 0, 1, 0, 3]) + b"a/b" + b"\x00"
    assert codec.encode_puback(7) == bytes([0x40, 2, 0, 7]) and codec.PINGREQ_PACKET == b"\xc0\x00"
    for n in (0, 127, 128, 16383, 16384, 262143):
        r = codec._remaining(n)
        assert codec.split_packet(b"\x30" + r + bytes(n)) == (3, 0, bytes(n), 1 + len(r) + n)


def test_decoder_is_bounded_and_rejects_malformed_packets():
    assert codec.split_packet(b"\x30") is None and codec.split_packet(b"\x30\x05ab") is None
    with pytest.raises(codec.MqttDecodeError):
        codec.split_packet(b"\x30\xff\xff\xff\xff\x01")                    # remaining length over 4 bytes
    with pytest.raises(codec.MqttDecodeError):
        codec.split_packet(b"\x30\xff\xff\xff\x7f")                        # over the packet cap
    for flags, body in ((0, b""), (0, b"\x00\x09abc"), (6, b"\x00\x01a"), (0, b"\x00\x01+"), (0, b"\x00\x02\xff\xfe"), (2, b"\x00\x01a")):
        with pytest.raises(codec.MqttDecodeError):
            codec.decode_publish(flags, body)
    p = codec.decode_publish(1, b"\x00\x03a/b" + b"hi")
    assert (p.topic, p.payload, p.qos, p.retain) == ("a/b", b"hi", 0, True)
    with pytest.raises(codec.MqttDecodeError):
        codec.decode_connack(b"\x00")


def test_topic_rules():
    assert codec.valid_topic_name("a/b/c") and not codec.valid_topic_name("a/+/c") and not codec.valid_topic_name("a/#")
    assert codec.valid_topic_filter("a/+/c") and codec.valid_topic_filter("a/#") and not codec.valid_topic_filter("a/#/c")
    assert not codec.valid_topic_filter("a+/b") and not codec.valid_topic_filter("") and not codec.valid_topic_name("x" * 300)


def test_only_subscriber_packets_can_be_encoded():
    assert {n for n in dir(codec) if n.startswith("encode_")} == {"encode_connect", "encode_subscribe", "encode_puback"}
    assert not any("publish" in n.lower() and n.startswith("encode") for n in dir(codec))


# ---- payload
def test_payload_convention():
    assert parse_payload(msg()) == (21.5, datetime(2026, 12, 14, 11, 59, 30, tzinfo=timezone.utc), "ok")
    v, t, s = parse_payload(b'{"value": 3}')
    assert (v, t, s) == (3, None, None)
    v, t, s = parse_payload(msg(ts="2026-12-14T11:59:30"))
    assert t.tzinfo is None                                                  # kept zone-less: the engine drops it, nothing repairs it
    for bad in (b"", b"nope", b"[1]", b'{"x":1}', b'{"value": NaN}', b'{"value":1,"timestamp":5}', b'{"value":1,"timestamp":"x"}',
                b'{"value":1,"state":""}', b'{"value":1,"state":' + b'"' + b"s" * 65 + b'"}', b"\xff\xfe", b"x" * 9000):
        with pytest.raises(PayloadError):
            parse_payload(bad)


def test_numbers_that_are_not_finite_floats_are_refused_before_the_engine():
    for huge in (b'{"value": 1' + b"0" * 400 + b"}", b'{"value": -1' + b"0" * 400 + b"}", b'{"value": 1e999}', b'{"value": -1e999}'):
        with pytest.raises(PayloadError) as e:
            parse_payload(huge)
        assert e.value.reason == "value_out_of_range"
    assert parse_payload(b'{"value": 1' + b"0" * 300 + b"}")[0] == 10 ** 300 * 1                   # large but a finite float: passed on
    assert parse_payload(b'{"value": true}')[0] is True and parse_payload(b'{"value": "x"}')[0] == "x"   # engine drops these (not numbers)
    with pytest.raises(PayloadError) as e:
        parse_payload(b'{"value": 1' + b"0" * 5000 + b"}")                                          # beyond Python's int-digit limit
    assert e.value.reason == "invalid_payload"


# ---- config and addresses
def test_broker_and_config_validation():
    assert parse_broker("host.example", True) == ("host.example", 8883) and parse_broker("10.0.0.5:1884", False) == ("10.0.0.5", 1884)
    for bad in ("", ":1883", "h:0", "h:x", "h:99999", "a b", "[::1]:1883"):
        with pytest.raises(ValueError):
            parse_broker(bad, False)
    assert MqttConfig.from_settings({"broker": "b", "username": "u"}).tls is True               # secure by default
    for bad in ({"broker": "b"}, {"username": "u"}, {"broker": "b", "username": "u", "tls": "maybe"},
                {"broker": "b", "username": "u", "listen_seconds": 0}, {"broker": "b", "username": "u", "max_messages": 0},
                {"broker": "b", "username": "u", "client_id": "é"}):
        with pytest.raises(ValueError) as e:
            MqttConfig.from_settings(bad)
        assert "invalid MQTT settings" in str(e.value)


def test_point_ids_round_trip_and_reject_anything_else():
    assert mc.parse_point_id(mc.point_id("a/b")) == "a/b"
    for bad in ("", "mqtt:", "mqtt:a/+", "mqtt:a/#", "a/b", "MQTT:a/b", None):
        with pytest.raises(ValueError):
            mc.parse_point_id(bad)


# ---- reads
def test_reads_latest_message_per_exact_topic_and_sends_only_subscriber_packets(broker):
    c = conn(broker)
    r = c.read_points(("mqtt:site/ahu1/temp", "mqtt:site/ahu1/hum", "mqtt:site/ahu1/fan"), NOON)
    by = {x.point_id: x for x in r.readings}
    assert by["mqtt:site/ahu1/temp"].value == 21.5 and by["mqtt:site/ahu1/fan"].state == "fault" and not r.failed
    assert by["mqtt:site/ahu1/temp"].sample_time == datetime(2026, 12, 14, 11, 59, 30, tzinfo=timezone.utc)
    time.sleep(0.2)
    assert set(broker.received_types) <= {codec.CONNECT, codec.SUBSCRIBE, codec.DISCONNECT}      # never a PUBLISH
    assert codec.PUBLISH not in broker.received_types and broker.seen_credentials == [("anzma", PW)]


def test_failures_are_counted_not_hidden(broker):
    broker.retained.update({"site/bad": b"not json", "site/future": msg(ts="2026-12-14T13:00:00Z"), "site/notime": msg(ts=None),
                            "site/naive": msg(ts="2026-12-14T11:59:30")})
    r = conn(broker).read_points(tuple("mqtt:site/" + t for t in ("bad", "future", "silent", "notime", "naive", "ahu1/temp")) + ("junk",), NOON)
    assert dict(r.failed) == {"invalid_payload": 1, "timestamp_in_future": 1, "no_message": 1, "invalid_point_id": 1}
    times = {x.point_id: x.sample_time for x in r.readings}
    assert times["mqtt:site/notime"] is None and times["mqtt:site/naive"].tzinfo is None          # passed on unrepaired; engine drops them


def test_unsubscribed_topics_from_the_broker_are_ignored(broker):
    broker.extra = {"site/ahu1/secret": msg(99)}
    c = conn(broker)
    r = c.read_points(("mqtt:site/ahu1/temp",), NOON)
    assert [x.point_id for x in r.readings] == ["mqtt:site/ahu1/temp"]


def test_refused_subscription_is_reported(broker):
    broker.suback_refuse = ("site/ahu1/temp",)
    r = conn(broker).read_points(("mqtt:site/ahu1/temp", "mqtt:site/ahu1/hum"), NOON)
    assert dict(r.failed) == {"subscription_refused": 1} and len(r.readings) == 1


def test_qos1_publishes_are_acknowledged(broker):
    broker.qos = 1
    r = conn(broker).read_points(("mqtt:site/ahu1/temp",), NOON)
    assert len(r.readings) == 1
    time.sleep(0.2)
    assert broker.acked == [7]


def test_message_cap_truncates_and_says_so(broker):
    r = conn(broker, max_messages=1).read_points(("mqtt:site/ahu1/temp", "mqtt:site/ahu1/hum"), NOON)
    assert r.truncated and len(r.readings) == 1


def test_one_connection_per_read_and_nothing_held_between(broker):
    c = conn(broker)
    c.read_points(("mqtt:site/ahu1/temp",), NOON)
    c.read_points(("mqtt:site/ahu1/temp",), NOON)
    assert broker.connections == 2 and len(set(broker.seen_client_ids)) == 1


# ---- connection failures are classified
@pytest.mark.parametrize("code,category", [(4, ErrorCategory.AUTHENTICATION), (5, ErrorCategory.AUTHORIZATION), (3, ErrorCategory.CONNECTION),
                                           (1, ErrorCategory.PROTOCOL)])
def test_connack_refusals_are_classified(broker, code, category):
    broker.connack_code = code
    with pytest.raises(ConnectorFailure) as e:
        conn(broker).read_points(("mqtt:site/ahu1/temp",), NOON)
    assert e.value.category is category and PW not in str(e.value) and PW not in repr(e.value.diagnostics)


def test_wrong_password_is_an_authentication_failure_and_not_retryable(broker):
    with pytest.raises(ConnectorFailure) as e:
        conn(broker, password="wrong").read_points(("mqtt:site/ahu1/temp",), NOON)
    assert e.value.category is ErrorCategory.AUTHENTICATION and e.value.retryable is False and "wrong" not in str(e.value)


def test_silent_garbage_and_dropped_brokers(broker):
    broker.silent = True
    with pytest.raises(ConnectorFailure) as e:
        conn(broker, timeout_seconds=0.3).read_points(("mqtt:site/ahu1/temp",), NOON)
    assert e.value.category is ErrorCategory.TIMEOUT and e.value.retryable
    broker.silent, broker.garbage = False, True
    with pytest.raises(ConnectorFailure) as e:
        conn(broker).read_points(("mqtt:site/ahu1/temp",), NOON)
    assert e.value.category is ErrorCategory.PROTOCOL
    broker.garbage, broker.drop_after_connack = False, True
    with pytest.raises(ConnectorFailure) as e:
        conn(broker).read_points(("mqtt:site/ahu1/temp",), NOON)
    assert e.value.category in (ErrorCategory.CONNECTION, ErrorCategory.TIMEOUT)


def test_unreachable_broker_is_a_connection_failure():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    cfg = MqttConfig.from_settings({"broker": f"127.0.0.1:{port}", "username": "anzma", "tls": False, "allow_cleartext": True,
                                    "timeout_seconds": 0.5})
    with pytest.raises(ConnectorFailure) as e:
        mc.MqttConnector(cfg, PW).read_points(("mqtt:a/b",), NOON)
    assert e.value.category is ErrorCategory.CONNECTION and e.value.retryable


def test_forbidden_broker_ranges_are_never_contacted():
    for host in ("169.254.169.254", "0.0.0.0", "224.0.0.1"):
        t = TcpTransport(host, 1883, tls=False)
        with pytest.raises(Exception) as e:
            t.connect(0.3)
        assert type(e.value).__name__ == "TransportError" and "forbidden" in str(e.value)


def test_tls_is_required_by_default_and_a_plain_broker_fails_the_handshake(broker):
    cfg = MqttConfig.from_settings({"broker": broker.address, "username": "anzma", "timeout_seconds": 0.5})
    with pytest.raises(ConnectorFailure) as e:
        mc.MqttConnector(cfg, PW).read_points(("mqtt:site/ahu1/temp",), NOON)
    assert e.value.category in (ErrorCategory.CONNECTION, ErrorCategory.TIMEOUT)
    assert broker.seen_credentials == []                                                       # no CONNECT, so no password was sent in clear


# ---- lifecycle
def test_test_connection_and_health(broker):
    c = conn(broker)
    t = c.test_connection()
    assert t.ok is True and c.health().status == "CONNECTED"
    assert set(broker.received_types) == {codec.CONNECT, codec.DISCONNECT}                # no subscription for a health check
    bad = conn(broker, password="x")
    t = bad.test_connection()
    assert t.ok is False and t.error_code == "AUTHENTICATION"
    h = bad.health()
    assert h.status == "DISCONNECTED" and h.error_code == "AUTHENTICATION"


def test_no_secret_in_repr(broker):
    c = conn(broker)
    assert PW not in repr(c) and PW not in repr(c._client) and "MqttConnector(...)" == repr(c)


# ---- SDK view and conformance
def test_sdk_view_requires_numeric_value_and_zoned_timestamp(broker):
    broker.retained["site/notime"] = msg(ts=None)
    out = conn(broker).read_current(("mqtt:site/ahu1/temp", "mqtt:site/notime"))
    assert [r.point_external_id for r in out] == ["mqtt:site/ahu1/temp"]
    assert out[0].observed_at == "2026-12-14T11:59:30Z" and out[0].quality == "UNKNOWN" and out[0].value == 21.5


def test_conformance(broker):
    c = conn(broker, topic_layout="site/{device}/{point}", discover_seconds=1)
    d = load_descriptor(mc.Path(mc.__file__).with_name("descriptor.json"), c.manifest)
    report = assert_conforms(c, c.manifest, d, probes={"telemetry.current": lambda: c.read_current(("mqtt:site/ahu1/temp",)),
                                                       "discovery.raw_tree": c.discover_nodes,
                                                       "discovery.points": lambda: c.discover_points("mqtt:site/ahu1")},
                             error_cases={"auth": (ConnectorFailure(ErrorCategory.AUTHENTICATION, "x"), ErrorCategory.AUTHENTICATION)},
                             secrets=[PW])
    assert "read_only" in report.checked and "timestamp_quality_honesty" in report.checked
