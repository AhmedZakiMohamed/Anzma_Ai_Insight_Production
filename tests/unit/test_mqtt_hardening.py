"""MQTT hardening: keep-alive, client identity, DNS fallback, cleartext policy, fragmented packets and TLS (loopback certificates only).

All offline and loopback: the broker is the in-process simulator; TLS uses throwaway certificates made by the local ``openssl`` binary
(skipped if absent). No real broker, no Core.
"""
import shutil
import socket
import subprocess
import threading
import time
from datetime import datetime, timezone

import pytest

from connectors.mqtt import codec, connector as mc
from connectors.mqtt.config import MqttConfig, derive_client_id
from connectors.mqtt.mapping import parse_mapping
from connectors.mqtt.simulator import MqttSimulator
from connectors.mqtt.transport import TcpTransport, TransportError, TransportTimeout
from connectors.engine import mapping as engine_mapping
from connectors.sdk import ConnectorFailure, ErrorCategory

NOON = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
PW = "s3cret-pw"
GOOD = b'{"value": 21.5, "timestamp": "2026-12-14T11:59:30Z", "state": "ok"}'


def settings(sim, **kw):
    return {"broker": sim.address, "username": "anzma", "tls": False, "allow_cleartext": True, "listen_seconds": 1.0, "timeout_seconds": 1.0, **kw}


def conn(sim, password=PW, instance_id="inst-default", **kw):
    return mc.MqttConnector(MqttConfig.from_settings(settings(sim, **kw), instance_id=instance_id), password)


@pytest.fixture
def broker():
    s = MqttSimulator(retained={"s/t": GOOD}).start()
    yield s
    s.stop()


# ---------------------------------------------------------------------------------------------------------- keep-alive
def test_the_simulator_really_drops_a_silent_client(broker):
    """Simulator realism: without this the keep-alive tests below would prove nothing."""
    broker.enforce_keepalive = True
    t = TcpTransport(*("127.0.0.1", broker.port), tls=False)
    t.connect(1)
    t.send(codec.encode_connect("raw-client", "anzma", PW, 1))
    assert t.recv_packet(time.monotonic() + 1)[0] == codec.CONNACK
    with pytest.raises(TransportError):
        t.recv_packet(time.monotonic() + 3)                      # silent for > 1.5 s: the broker closes the connection
    assert broker.keepalive_expired == 1
    t.close()


def test_a_long_listen_window_survives_by_sending_pingreq(broker):
    broker.enforce_keepalive = True
    c = conn(broker, keepalive_seconds=1, listen_seconds=3.0)
    start = time.monotonic()
    r = c.read_points(("mqtt:s/t", "mqtt:s/silent"), NOON)           # one topic never answers, so the window stays open to the end
    assert time.monotonic() - start >= 2.9
    assert broker.keepalive_expired == 0 and broker.pings >= 4        # half the 1 s keep-alive: about every 0.5 s
    assert [x.point_id for x in r.readings] == ["mqtt:s/t"] and dict(r.failed) == {"no_message": 1}


def test_a_missing_pingresp_is_a_retryable_timeout(broker):
    broker.ignore_pings = True
    c = conn(broker, keepalive_seconds=1, listen_seconds=5.0, timeout_seconds=0.3)
    start = time.monotonic()
    with pytest.raises(ConnectorFailure) as e:
        c.read_points(("mqtt:s/t", "mqtt:s/silent"), NOON)
    assert e.value.category is ErrorCategory.TIMEOUT and e.value.retryable and "PINGREQ" in e.value.message
    assert 0.6 < time.monotonic() - start < 2.0 and broker.pings == 1       # failed at ~0.5 s + 0.3 s, not after the 5 s window


def test_a_short_window_sends_no_ping_and_keepalive_is_declared_in_connect(broker):
    conn(broker, keepalive_seconds=30).read_points(("mqtt:s/t",), NOON)
    assert broker.pings == 0
    assert codec.encode_connect("c", "u", "p", 45)[10:12] == (45).to_bytes(2, "big")
    for bad in (0, 601, True, 1.5, "x"):
        with pytest.raises(ValueError):
            MqttConfig.from_settings(settings(broker, keepalive_seconds=bad))


# ------------------------------------------------------------------------------------------------------- client identity
def test_client_ids_are_deterministic_stable_short_and_per_instance():
    a = derive_client_id("plant-a", "b.example", 8883, "u")
    assert a == derive_client_id("plant-a", "B.example", 8883, "u") and a.startswith("anzma-") and len(a) + 2 <= 23   # spec minimum
    assert len({a, derive_client_id("plant-b", "b.example", 8883, "u"), derive_client_id("plant-a", "b.example", 8883, "v"),
                derive_client_id("plant-a", "b.example", 1884, "u"), derive_client_id("plant-a", "c.example", 8883, "u")}) == 5
    cfg = lambda iid, **kw: MqttConfig.from_settings({"broker": "b", "username": "u", **kw}, instance_id=iid)
    assert cfg("plant-a").client_id == derive_client_id("plant-a", "b", 8883, "u") and cfg("plant-a").client_id != cfg("plant-b").client_id
    assert cfg("plant-a", client_id="plant-1").client_id == "plant-1"                     # an explicit id still wins
    assert cfg(None).client_id.startswith("anzma-")                                       # settings-only validation needs no instance id
    for bad in ("", "x" * 21, "bad id", "é"):
        with pytest.raises(ValueError):
            MqttConfig.from_settings({"broker": "b", "username": "u", "client_id": bad})


def _hold(connector, topics, out):
    try:
        out.append(connector.read_points(topics, NOON))
    except ConnectorFailure as exc:
        out.append(exc)


def test_two_instances_on_one_broker_do_not_take_each_other_over(broker):
    a = conn(broker, instance_id="inst-a", listen_seconds=1.2)
    b = conn(broker, instance_id="inst-b", listen_seconds=1.2)
    assert a._config.client_id != b._config.client_id
    out = []
    threads = [threading.Thread(target=_hold, args=(c, ("mqtt:s/t", "mqtt:s/silent"), out)) for c in (a, b)]
    [t.start() for t in threads]
    [t.join(10) for t in threads]
    assert broker.takeovers == [] and len(out) == 2 and all(not isinstance(x, Exception) for x in out)
    assert len(set(broker.seen_client_ids)) == 2


def test_health_never_takes_over_a_running_poll_of_the_same_instance(broker):
    c = conn(broker, listen_seconds=1.2)
    out = []
    t = threading.Thread(target=_hold, args=(c, ("mqtt:s/t", "mqtt:s/silent"), out))
    t.start()
    time.sleep(0.3)
    assert c.health().status == "CONNECTED"                       # a health session while the poll window is open
    t.join(10)
    assert broker.takeovers == [] and not isinstance(out[0], Exception)
    assert {cid.rsplit("-", 1)[1] for cid in broker.seen_client_ids} == {"p", "h"}


def test_the_simulator_models_takeover_and_the_adapter_reports_it_as_a_connection_loss(broker):
    """Two instances forced onto ONE explicit client id: the earlier session is dropped by the broker (MQTT-3.1.4-2). The adapter must not
    hang or return partial data silently: the dropped poll fails as a retryable CONNECTION error."""
    a = conn(broker, client_id="shared", listen_seconds=2.0)
    b = conn(broker, client_id="shared", listen_seconds=0.5)
    out = []
    t = threading.Thread(target=_hold, args=(a, ("mqtt:s/t", "mqtt:s/silent"), out))
    t.start()
    time.sleep(0.4)
    b.read_points(("mqtt:s/t",), NOON)
    t.join(10)
    assert broker.takeovers == ["shared-p"]
    assert isinstance(out[0], ConnectorFailure) and out[0].category is ErrorCategory.CONNECTION and out[0].retryable


# ----------------------------------------------------------------------------------------------------- fragmented packets
@pytest.mark.parametrize("chunk", [1, 2, 7])
def test_packets_split_across_tcp_segments_are_reassembled(chunk):
    sim = MqttSimulator(retained={"s/t": GOOD, "s/u": GOOD.replace(b"21.5", b"22.5")}, fragment=chunk).start()
    try:
        r = conn(sim, listen_seconds=3.0, timeout_seconds=3.0).read_points(("mqtt:s/t", "mqtt:s/u"), NOON)
        assert sorted((x.point_id, x.value) for x in r.readings) == [("mqtt:s/t", 21.5), ("mqtt:s/u", 22.5)] and not r.failed
    finally:
        sim.stop()


def test_a_large_retained_message_is_reassembled_and_an_oversized_one_is_a_protocol_error():
    big = b'{"value": 1, "timestamp": "2026-12-14T11:59:30Z", "state": "ok", "pad": "' + b"x" * 7000 + b'"}'
    sim = MqttSimulator(retained={"s/t": big}, fragment=500).start()
    try:
        assert len(conn(sim, timeout_seconds=3.0, listen_seconds=3.0).read_points(("mqtt:s/t",), NOON).readings) == 1
        sim.retained["s/t"] = b"x" * (codec.MAX_PACKET + 10)
        with pytest.raises(ConnectorFailure) as e:
            conn(sim).read_points(("mqtt:s/t",), NOON)
        assert e.value.category is ErrorCategory.PROTOCOL
    finally:
        sim.stop()


# --------------------------------------------------------------------------------------------- mapping validation at load
def _doc(ids):
    doc = {"format": "mqtt-site-mapping/1", "source_code": "s", "building_code": "B", "origin": "lab_restored_backup",
           "inventory_snapshot_ref": "sha256:" + "ab" * 32, "alarm_sources": [], "review": {"status": "draft"},
           "points": [{"point_external_id": i, "asset_external_id": f"a{n}", "metric_code": "temperature", "source_unit": "C",
                       "conversion": "identity_C", "quality_rules": {"ok": "GOOD"}} for n, i in enumerate(ids)]}
    return doc


def test_invalid_topic_mappings_are_rejected_when_loaded():
    assert parse_mapping(_doc(["mqtt:a/b", "mqtt:c"])).points
    for bad in (["mqtt:#"], ["mqtt:a/#"], ["mqtt:+/b"], ["mqtt:"], ["a/b"], ["mqtt:a/b", "mqtt:a/+"], ["MQTT:a/b"], ["mqtt:" + "a" * 300]):
        with pytest.raises(engine_mapping.MappingError) as e:
            parse_mapping(_doc(bad))
        assert "mqtt" not in str(e.value).replace("MQTT", "").replace("'mqtt:'", "")      # names the entry number, not the id
    with pytest.raises(engine_mapping.MappingError):
        parse_mapping(_doc([f"mqtt:t/{i}" for i in range(mc.MAX_POINTS + 1)]))


# --------------------------------------------------------------------------------------------- DNS fallback and addresses
def test_every_resolved_address_can_be_tried(broker, monkeypatch):
    dead = socket.socket(); dead.bind(("127.0.0.1", 0)); dead_port = dead.getsockname()[1]; dead.close()
    v = lambda p: (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", p))
    monkeypatch.setattr("connectors.mqtt.transport.socket.getaddrinfo", lambda host, port, *a, **kw: [v(dead_port), v(broker.port)])
    t = TcpTransport("broker.test", broker.port, tls=False)
    t.connect(2)                                                # the first address refuses, the second answers
    t.send(codec.encode_connect("dns-fallback", "anzma", PW, 30))
    assert t.recv_packet(time.monotonic() + 1)[0] == codec.CONNACK
    t.close()


def test_a_black_holed_first_address_cannot_use_up_the_deadline_of_the_others(monkeypatch):
    budgets = []
    monkeypatch.setattr("connectors.mqtt.transport.socket.getaddrinfo", lambda host, port, *a, **kw: [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port)) for ip in ("10.0.0.1", "10.0.0.2", "10.0.0.3", "10.0.0.4")])

    def create(address, timeout=None):
        budgets.append(timeout)
        raise socket.timeout("black hole")
    monkeypatch.setattr("connectors.mqtt.transport.socket.create_connection", create)
    with pytest.raises(TransportError):
        TcpTransport("x.test", 1883, tls=False).connect(4.0)
    assert len(budgets) == 4 and all(0.9 < b <= 1.01 for b in budgets[:1]) and budgets[-1] > 0.9   # each address gets about 1 s of 4 s


def test_a_name_that_resolves_to_any_forbidden_address_is_refused_before_any_connection(monkeypatch):
    def fake(host, port, *a, **kw):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port)), (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", port))]
    monkeypatch.setattr("connectors.mqtt.transport.socket.getaddrinfo", fake)
    monkeypatch.setattr("connectors.mqtt.transport.socket.create_connection", lambda *a, **k: pytest.fail("a connection was attempted"))
    for tls in (True, False):
        with pytest.raises(TransportError) as e:
            TcpTransport("rebind.test", 1883, tls=tls).connect(1)
        assert "forbidden" in str(e.value)


def test_the_connect_deadline_covers_all_addresses(monkeypatch):
    def fake(host, port, *a, **kw):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))] * 3
    monkeypatch.setattr("connectors.mqtt.transport.socket.getaddrinfo", fake)
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    with pytest.raises(TransportError):
        TcpTransport("x.test", port, tls=False).connect(0.5)


# ------------------------------------------------------------------------------------------------- cleartext/TLS policy
def test_cleartext_needs_an_explicit_opt_in_and_never_goes_to_a_public_address(monkeypatch):
    for bad in ({"tls": False}, {"tls": "false"}, {"tls": False, "allow_cleartext": False}, {"allow_cleartext": "maybe"}):
        with pytest.raises(ValueError):
            MqttConfig.from_settings({"broker": "10.0.0.5", "username": "u", **bad})
    cfg = MqttConfig.from_settings({"broker": "10.0.0.5", "username": "u", "tls": False, "allow_cleartext": True})
    assert cfg.tls is False and cfg.port == 1883
    assert MqttConfig.from_settings({"broker": "10.0.0.5", "username": "u"}).tls is True and cfg.allow_cleartext
    monkeypatch.setattr("connectors.mqtt.transport.socket.create_connection", lambda *a, **k: pytest.fail("a connection was attempted"))
    for public in ("8.8.8.8", "1.1.1.1"):
        with pytest.raises(TransportError) as e:
            TcpTransport(public, 1883, tls=False).connect(1)
        assert "cleartext" in str(e.value)
    monkeypatch.undo()
    # private/loopback cleartext stays allowed (checked by the simulator tests); a public broker over TLS is not blocked by the cleartext rule
    from connectors.mqtt.transport import TcpTransport as T
    assert T("8.8.8.8", 8883, tls=True)._tls is True


# ---------------------------------------------------------------------------------------------------- TLS on loopback
@pytest.fixture(scope="module")
def certs(tmp_path_factory):
    if not shutil.which("openssl"):
        pytest.skip("openssl binary not available")
    d = tmp_path_factory.mktemp("tls")

    def make(name, cn, san):
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(d / f"{name}.key"), "-out", str(d / f"{name}.pem"),
                        "-days", "2", "-subj", f"/CN={cn}", "-addext", f"subjectAltName={san}"], check=True, capture_output=True)
    make("good", "broker.test", "IP:127.0.0.1,DNS:localhost")
    make("other", "other.test", "DNS:other.test")
    return d


def tls_broker(certs, name="good", **kw):
    return MqttSimulator(retained={"s/t": GOOD}, tls=(str(certs / f"{name}.pem"), str(certs / f"{name}.key")), **kw).start()


def tls_conn(sim, **kw):
    return mc.MqttConnector(MqttConfig.from_settings({"broker": sim.address, "username": "anzma", "listen_seconds": 1.0, "timeout_seconds": 2.0, **kw}), PW)


def test_tls_with_the_trusted_ca_and_matching_ip_name_works_end_to_end(certs):
    sim = tls_broker(certs)
    try:
        r = tls_conn(sim, ca_file=str(certs / "good.pem")).read_points(("mqtt:s/t",), NOON)
        assert [x.value for x in r.readings] == [21.5] and sim.seen_credentials == [("anzma", PW)]
    finally:
        sim.stop()


@pytest.mark.parametrize("scenario", ["no_ca_system_store", "different_ca", "hostname_mismatch"])
def test_tls_verification_failures_refuse_the_connection_and_the_password_is_never_sent(certs, scenario):
    sim = tls_broker(certs, "other" if scenario == "hostname_mismatch" else "good")
    ca = {"no_ca_system_store": None, "different_ca": str(certs / "other.pem"), "hostname_mismatch": str(certs / "other.pem")}[scenario]
    try:
        c = tls_conn(sim, **({"ca_file": ca} if ca else {}))
        with pytest.raises(ConnectorFailure) as e:
            c.read_points(("mqtt:s/t",), NOON)
        assert e.value.category is ErrorCategory.CONNECTION and PW not in str(e.value) and "Certificate" not in e.value.message
        assert sim.seen_credentials == [] and codec.CONNECT not in sim.received_types       # no MQTT byte, so no password, crossed
    finally:
        sim.stop()


def test_tls_is_not_relaxed_by_any_setting():
    import inspect
    from connectors.mqtt import transport
    src = inspect.getsource(transport)
    for weak in ("CERT_NONE", "check_hostname = False", "_create_unverified_context", "verify_mode"):
        assert weak not in src
