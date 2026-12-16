"""P7-2 first slice, C1: what each adapter and the Core sink will contact TODAY, pinned by tests. NO packet is sent: addresses are IP literals, sockets
are replaced by recorders, and nothing here touches a real network or system.

Destination classes: loopback, private (RFC 1918), link-local (includes the cloud metadata address 169.254.169.254), unspecified, multicast, public.

Findings pinned here (owner decision D12 keeps the adapter-level changes as SEPARATE approvals; changing one of these behaviours is a deliberate act and
must update the matching test):
  * S-7a  EBO has NO peer-class check at all: a configured link-local/metadata, unspecified or multicast HTTPS host is contacted as given.
  * S-7b  REST checks the peer AFTER the TCP connection is made and BEFORE any request bytes or the token are sent (a connection to the address is made).
  * S-7c  The Core sink has no peer policy (the Core URL comes from the operator's environment); it requires HTTPS outside loopback.
"""
import socket
import ssl
from pathlib import Path

import pytest

from connectors.bacnet_ip import transport as bacnet_transport
from connectors.bacnet_ip.transport import TransportError as BacnetTransportError, TransportTimeout as BacnetTimeout, UdpTransport, parse_address
from connectors.ebo_ews.config import ConfigError, EboConfig
from connectors.mqtt.transport import TcpTransport, TransportError as MqttTransportError
from connectors.reference_rest import connector as rest_connector
from connectors.runner.service import peer_blocked
from connectors.runtime import HttpCoreSink

CLASSES = {"loopback": "127.0.0.1", "private": "10.20.30.40", "link-local": "169.254.10.10", "metadata": "169.254.169.254",
           "unspecified": "0.0.0.0", "multicast": "224.0.0.251", "public": "93.184.216.34"}
ALWAYS_BLOCKED = {"link-local", "metadata", "unspecified", "multicast"}


# ---------------------------------------------------------------------------------------- the shared function (REST, MQTT use it)
@pytest.mark.parametrize("name,address", CLASSES.items())
def test_peer_blocked_classes(name, address):
    assert peer_blocked(address, strict=False) is (name in ALWAYS_BLOCKED)
    assert peer_blocked(address, strict=True) is (name != "public")


@pytest.mark.parametrize("address", ["::ffff:169.254.169.254", "::ffff:0.0.0.0", "::1", "fe80::1", "ff02::1", "::", "garbage", ""])
def test_peer_blocked_handles_ipv6_forms_and_garbage(address):
    assert peer_blocked(address, strict=False) is (address != "::1")      # only the IPv6 loopback is allowed in the non-strict mode


# ---------------------------------------------------------------------------------------------------------------------------- MQTT
@pytest.mark.parametrize("name,address", CLASSES.items())
def test_mqtt_transport_per_destination_class_tls_on(name, address):
    transport = TcpTransport(address, 8883, tls=True)
    if name in ALWAYS_BLOCKED:
        with pytest.raises(MqttTransportError, match="forbidden range"):
            transport._addresses()
    else:
        assert transport._addresses() == [(address, 8883)]               # loopback, private AND public are reachable with TLS


@pytest.mark.parametrize("name,address", CLASSES.items())
def test_mqtt_cleartext_is_additionally_refused_to_public_addresses(name, address):
    transport = TcpTransport(address, 1883, tls=False)
    if name in ALWAYS_BLOCKED | {"public"}:
        with pytest.raises(MqttTransportError, match="forbidden range"):
            transport._addresses()
    else:
        assert transport._addresses() == [(address, 1883)]


def test_mqtt_refuses_a_name_when_any_resolved_address_is_forbidden(monkeypatch):
    infos = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", 8883)), (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", 8883))]
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: infos)
    with pytest.raises(MqttTransportError, match="forbidden range"):
        TcpTransport("rebind.example", 8883, tls=True)._addresses()


# --------------------------------------------------------------------------------------------------------------------------- BACnet
@pytest.mark.parametrize("name,address", CLASSES.items())
def test_bacnet_address_parsing_per_destination_class(name, address):
    if name in ALWAYS_BLOCKED:
        with pytest.raises(ValueError, match="unicast host"):
            parse_address(address)
    else:
        assert parse_address(address) == (address, 47808)
    with pytest.raises(ValueError):
        parse_address("255.255.255.255")                                      # limited broadcast


class _SocketRecorder:
    def __init__(self):
        self.sent = []

    def sendto(self, payload, destination):
        self.sent.append(destination)

    def settimeout(self, value):
        pass

    def recvfrom(self, size):
        raise socket.timeout()

    def close(self):
        pass


@pytest.mark.parametrize("name,address", CLASSES.items())
def test_bacnet_transport_rechecks_the_resolved_address_before_sending(name, address):
    t = UdpTransport("127.0.0.1")
    t._sock.close()
    t._sock = recorder = _SocketRecorder()
    if name in ALWAYS_BLOCKED:
        with pytest.raises(BacnetTransportError):            # (the refusal reason is re-wrapped: the message is only "TransportError")
            t.request((address, 47808), b"x", lambda d: None, 0.05)
        assert recorder.sent == []                                            # nothing was sent
    else:
        with pytest.raises(BacnetTimeout):
            t.request((address, 47808), b"x", lambda d: None, 0.05)
        assert recorder.sent == [(address, 47808)]                            # loopback, private and PUBLIC devices are all contacted


def test_bacnet_resolution_to_a_forbidden_address_is_refused_at_use_time(monkeypatch):
    t = UdpTransport("127.0.0.1")
    t._sock.close()
    t._sock = recorder = _SocketRecorder()
    monkeypatch.setattr(bacnet_transport.socket, "gethostbyname", lambda name: "169.254.169.254")
    with pytest.raises(BacnetTransportError):
        t.request(("device.example", 47808), b"x", lambda d: None, 0.05)
    assert recorder.sent == []


# ------------------------------------------------------------------------------------------------------------ REST (reference adapter)
class _FakeSock:
    def __init__(self, peer):
        self._peer = peer
        self.closed = False

    def getpeername(self):
        return (self._peer, 80)

    def close(self):
        self.closed = True


def _rest_connect(peer, strict=False):
    """Drive the adapter's connection class with a fake connected socket: returns (raised, socket_closed)."""
    class Base:
        def connect(self):
            self.sock = _FakeSock(peer)
    live = []
    connection = rest_connector._checked(Base, lambda address: not peer_blocked(address, strict=strict), live)()
    try:
        connection.connect()
    except OSError as exc:
        return str(exc), connection.sock.closed
    return None, connection.sock.closed


@pytest.mark.parametrize("name,address", CLASSES.items())
def test_rest_checks_the_connected_peer_before_any_request_bytes(name, address):
    raised, closed = _rest_connect(address)
    if name in ALWAYS_BLOCKED:
        assert raised == "peer address not allowed" and closed is True       # S-7b: the TCP connection existed; the token was never written
    else:
        assert raised is None and closed is False


def test_rest_url_validation_is_scheme_and_credentials_only_not_a_destination_policy():
    for url in ("https://169.254.169.254", "https://10.0.0.5", "http://localhost:8080", "http://127.0.0.1:9"):
        rest_connector._validate_url(url, "base_url")                         # accepted: the peer check happens at connection time
    for url in ("http://10.0.0.5", "ftp://x", "https://u:p@x", "https://x?q=1", "https://x#f", ""):
        with pytest.raises(Exception):
            rest_connector._validate_url(url, "base_url")


# ------------------------------------------------------------------------------------------------------------------------------- EBO
@pytest.mark.parametrize("url,ok", [("https://169.254.169.254", True), ("https://10.0.0.5:8443", True), ("https://ebo.example", True),
                                    ("http://127.0.0.1:8080", True), ("http://localhost", True), ("http://10.0.0.5", False),
                                    ("http://ebo.example", False), ("ftp://x", False), ("https://u:p@x", False), ("https://x/path", False)])
def test_ebo_configuration_rules_are_scheme_and_shape_only(url, ok):
    if ok:
        assert EboConfig(url, "u", "p").base_url.startswith(url.split("//")[0])
    else:
        with pytest.raises(ConfigError):
            EboConfig(url, "u", "p")


@pytest.mark.parametrize("address", ["169.254.169.254", "169.254.10.10", "0.0.0.0", "224.0.0.251"])
def test_ebo_contacts_a_forbidden_class_address_as_configured_today_finding_S7a(monkeypatch, address):
    """The real EBO client is driven with every socket connect replaced by a recorder that refuses: nothing leaves this machine.
    Today the EBO adapter attempts the connection to the configured address; REST, MQTT and BACnet would not. A future peer check (separate approval)
    flips this assertion."""
    pytest.importorskip("zeep")
    pytest.importorskip("requests")
    attempts = []

    def refuse(self, destination, *args):
        attempts.append(destination[:2])
        raise ConnectionRefusedError("recorded, not sent")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    from connectors.ebo_ews.registration import registration
    connector = registration().build({"base_url": f"https://{address}", "user": "u", "timeout": 1}, {"password": "p"})
    result = connector.test_connection()
    assert result.ok is False and result.error_code == "CONNECTION_FAILED"
    assert (address, 443) in attempts


def test_ebo_sources_contain_no_peer_check():
    source = "".join(p.read_text() for p in Path(__file__).resolve().parents[2].joinpath("connectors", "ebo_ews").glob("*.py"))
    assert "peer_blocked" not in source and "is_link_local" not in source          # S-7a, pinned statically as well


# --------------------------------------------------------------------------------------------------------------------- Core sink (S-7c)
@pytest.mark.parametrize("url,ok", [("https://core.example", True), ("https://169.254.169.254", True), ("https://10.0.0.5:8443", True),
                                    ("http://localhost:8080", True), ("http://127.0.0.1:1", True), ("http://10.0.0.5", False),
                                    ("http://core.example", False)])
def test_core_sink_requires_https_outside_loopback_and_has_no_destination_policy(url, ok):
    if ok:
        HttpCoreSink(url, "key-12345678")
    else:
        with pytest.raises(ValueError):
            HttpCoreSink(url, "key-12345678")


# ------------------------------------------------------------------------------------------------------------- a summary that fails loudly
def test_the_inventory_matches_the_documented_matrix():
    """The reviewed matrix (reachable = True). A change to any adapter's destination policy must change this table on purpose."""
    matrix = {
        "mqtt-tls": {"loopback": True, "private": True, "link-local": False, "metadata": False, "unspecified": False, "multicast": False, "public": True},
        "mqtt-cleartext": {"loopback": True, "private": True, "link-local": False, "metadata": False, "unspecified": False, "multicast": False, "public": False},
        "bacnet": {"loopback": True, "private": True, "link-local": False, "metadata": False, "unspecified": False, "multicast": False, "public": True},
        "rest": {"loopback": True, "private": True, "link-local": False, "metadata": False, "unspecified": False, "multicast": False, "public": True},
        "ebo": {c: True for c in CLASSES},
    }
    observed = {"mqtt-tls": {}, "mqtt-cleartext": {}, "bacnet": {}, "rest": {}}
    for name, address in CLASSES.items():
        for key, tls in (("mqtt-tls", True), ("mqtt-cleartext", False)):
            try:
                TcpTransport(address, 1, tls=tls)._addresses()
                observed[key][name] = True
            except MqttTransportError:
                observed[key][name] = False
        try:
            parse_address(address)
            observed["bacnet"][name] = True
        except ValueError:
            observed["bacnet"][name] = False
        observed["rest"][name] = _rest_connect(address)[0] is None
    for key, row in observed.items():
        assert row == matrix[key], key
