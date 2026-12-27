"""The runtime's staged connection test (connectors/runtime/connection_test.py) and its operator route.

Backend unit tests with fake clients, injected resolver/TCP/TLS functions and in-process loopback HTTP. NO real BMS, NO EBO request, NO
live TLS handshake: every network step is a fake. Real-BMS behaviour is therefore UNVERIFIED by this file.
"""
from __future__ import annotations

import json
import ssl
import urllib.request

import pytest

from connectors.bacnet_ip.registration import registration as bacnet_registration
from connectors.ebo_ews.client import AuthenticationFailed, EwsError, EwsTimeout
from connectors.ebo_ews.registration import registration as ebo_registration
from connectors.mqtt.registration import registration as mqtt_registration
from connectors.runtime.connection_test import (CA_NAME, STAGES, BusyError, ConnectionTester, DestinationPolicy, _tls_reason)
from connectors.runtime.operator_api import OperatorServer
from connectors.runtime.registry import ConnectorRegistry

PASSWORD = "S3cret-Pa55-word!"
GOOD = {"base_url": "https://bms.site.test", "user": "svc-anzma", "ca_file": "site-root-ca.pem"}


class FakeEws:
    def __init__(self, behaviour="ok"):
        self.behaviour, self.calls = behaviour, 0

    def get_web_service_information(self):
        self.calls += 1
        if self.behaviour == "auth":
            raise AuthenticationFailed()
        if self.behaviour == "timeout":
            raise EwsTimeout()
        if self.behaviour == "error":
            raise EwsError("boom")
        return {"x": 1}


class Net:
    """Recorded fake network: nothing leaves the process."""
    def __init__(self, tcp=None, tls=None):
        self.tcp_error, self.tls_error, self.tcp_calls, self.tls_calls = tcp, tls, [], []

    def tcp(self, address, port, timeout):
        self.tcp_calls.append((address, port))
        if self.tcp_error:
            raise self.tcp_error

    def tls(self, address, port, server_name, ca_file, verify, timeout):
        self.tls_calls.append((address, port, server_name, ca_file, verify))
        if self.tls_error:
            raise self.tls_error
        return {"tls_version": "TLSv1.3"}


def make(behaviour="ok", net=None, allowed=("bms.site.test", "10.20.0.0/16"), resolver=None, tmp_path=None, with_ca=True):
    registry = ConnectorRegistry()
    fake = FakeEws(behaviour)
    registry.register(ebo_registration(client_factory=lambda config: fake))
    registry.register(bacnet_registration())
    registry.register(mqtt_registration())
    net = net or Net()
    if tmp_path is not None and with_ca:
        (tmp_path / "site-root-ca.pem").write_text("pem")
    policy = DestinationPolicy(allowed, resolver=resolver or (lambda host, port: ["10.20.1.5"]))
    tester = ConnectionTester(registry, policy, ca_dir=str(tmp_path or "/nonexistent"), tcp_connect=net.tcp, tls_handshake=net.tls)
    return tester, fake, net


def statuses(result):
    return {s["id"]: s["status"] for s in result["stages"]}


# ------------------------------------------------------------------------------------------------ success
def test_connected_runs_every_stage_in_order_and_reports_only_what_ran(tmp_path):
    tester, fake, net = make(tmp_path=tmp_path)
    result = tester.run("anzma.ebo-ews", GOOD, {"password": PASSWORD})
    assert result["ok"] and result["failed_stage"] is None and result["category"] is None
    assert [s["id"] for s in result["stages"]] == list(STAGES)
    assert statuses(result) == {"configuration": "passed", "destination": "passed", "dns": "passed", "tcp": "passed", "tls": "passed",
                                "authentication": "passed", "protocol": "passed", "read_service": "passed"}
    assert result["not_tested"] == ["read_authorization"]            # never claimed
    assert fake.calls == 1 and net.tcp_calls == [("10.20.1.5", 443)]
    assert net.tls_calls == [("10.20.1.5", 443, "bms.site.test", str(tmp_path / "site-root-ca.pem"), True)]
    assert all(s["started_at"] is None or s["started_at"].endswith("Z") for s in result["stages"])


def test_secrets_never_appear_in_the_result_or_the_log(tmp_path, caplog):
    tester, _, _ = make(behaviour="auth", tmp_path=tmp_path)
    with caplog.at_level("DEBUG"):
        result = tester.run("anzma.ebo-ews", GOOD, {"password": PASSWORD})
    assert PASSWORD not in json.dumps(result) and PASSWORD not in caplog.text


# ------------------------------------------------------------------------------------------------ failures are classified per stage
def test_authentication_failure_is_its_own_stage_and_stops_there(tmp_path):
    tester, _, _ = make(behaviour="auth", tmp_path=tmp_path)
    result = tester.run("anzma.ebo-ews", GOOD, {"password": PASSWORD})
    assert not result["ok"] and (result["category"], result["code"], result["failed_stage"]) == ("authentication", "AUTH_REJECTED", "authentication")
    assert statuses(result)["tls"] == "passed" and statuses(result)["protocol"] == "not_run" and statuses(result)["read_service"] == "not_run"
    assert "lock" in [s for s in result["stages"] if s["id"] == "authentication"][0]["hint"]


@pytest.mark.parametrize("behaviour,category,code,stage", [("timeout", "timeout", "PROTOCOL_TIMEOUT", "protocol"),
                                                           ("error", "protocol", "PROTOCOL_FAILED", "protocol")])
def test_timeout_and_protocol_failures_are_distinguished(tmp_path, behaviour, category, code, stage):
    tester, _, _ = make(behaviour=behaviour, tmp_path=tmp_path)
    result = tester.run("anzma.ebo-ews", GOOD, {"password": PASSWORD})
    assert (result["category"], result["code"], result["failed_stage"]) == (category, code, stage)


@pytest.mark.parametrize("error,code,category", [(ConnectionRefusedError(), "TCP_REFUSED", "network"), (TimeoutError(), "TCP_TIMEOUT", "timeout"),
                                                 (OSError("no route to host 10.20.1.5"), "TCP_UNREACHABLE", "network")])
def test_tcp_failures_stop_before_tls_and_authentication(tmp_path, error, code, category):
    net = Net(tcp=error)
    tester, fake, _ = make(net=net, tmp_path=tmp_path)
    result = tester.run("anzma.ebo-ews", GOOD, {"password": PASSWORD})
    assert (result["category"], result["code"], result["failed_stage"]) == (category, code, "tcp")
    assert net.tls_calls == [] and fake.calls == 0                  # the credential was never sent to a host that did not answer
    assert statuses(result)["authentication"] == "not_run"
    assert "10.20.1.5" not in [s for s in result["stages"] if s["id"] == "tcp"][0]["message"]     # OS error text is never relayed


def _verify_error(message):
    exc = ssl.SSLCertVerificationError(1, "x")
    exc.verify_message = message
    return exc


@pytest.mark.parametrize("message,code", [("self-signed certificate in certificate chain", "TLS_UNKNOWN_CA"),
                                          ("unable to get local issuer certificate", "TLS_UNKNOWN_CA"),
                                          ("Hostname mismatch, certificate is not valid for 'x'", "TLS_HOSTNAME_MISMATCH"),
                                          ("IP address mismatch, certificate is not valid for '1.2.3.4'", "TLS_HOSTNAME_MISMATCH"),
                                          ("certificate has expired", "TLS_CERT_EXPIRED"), ("something else", "TLS_CERT_INVALID")])
def test_tls_certificate_failures_are_classified_and_never_skip_verification(tmp_path, message, code):
    net = Net(tls=_verify_error(message))
    tester, fake, _ = make(net=net, tmp_path=tmp_path)
    result = tester.run("anzma.ebo-ews", GOOD, {"password": PASSWORD})
    assert (result["category"], result["code"], result["failed_stage"]) == ("tls", code, "tls")
    assert fake.calls == 0 and net.tls_calls[0][4] is True          # verification stayed on; the credential was not sent
    assert _tls_reason(_verify_error(message))[0] == code


def test_missing_ca_file_is_a_tls_failure_with_guidance(tmp_path):
    tester, fake, net = make(tmp_path=tmp_path, with_ca=False)
    result = tester.run("anzma.ebo-ews", GOOD, {"password": PASSWORD})
    assert (result["code"], result["failed_stage"]) == ("CA_FILE_NOT_FOUND", "tls") and net.tls_calls == [] and fake.calls == 0


def test_tls_handshake_failure_and_timeout(tmp_path):
    for error, code in ((ssl.SSLError("bad record"), "TLS_HANDSHAKE_FAILED"), (TimeoutError(), "TLS_TIMEOUT")):
        tester, fake, _ = make(net=Net(tls=error), tmp_path=tmp_path)
        assert tester.run("anzma.ebo-ews", GOOD, {"password": PASSWORD})["code"] == code and fake.calls == 0


# ------------------------------------------------------------------------------------------------ configuration validation
@pytest.mark.parametrize("settings,secrets,code", [
    ({**GOOD, "base_url": "http://bms.site.test"}, {"password": PASSWORD}, "SETTINGS_INVALID"),       # EBO requires HTTPS outside loopback
    ({**GOOD, "unknown_setting": 1}, {"password": PASSWORD}, "SETTINGS_INVALID"),
    ({**GOOD, "password": "x"}, {"password": PASSWORD}, "SETTINGS_INVALID"),                         # a credential is never a setting
    ({**GOOD, "verify_tls": False}, {"password": PASSWORD}, "SETTINGS_INVALID"),                     # ca_file cannot be combined with verify off
    (GOOD, {}, "SETTINGS_INVALID"),                                                                    # missing secret
    (GOOD, {"password": ""}, "CREDENTIAL_INVALID"), (GOOD, {"password": "a\nb"}, "CREDENTIAL_INVALID"),
    ({**GOOD, "ca_file": "../etc/passwd"}, {"password": PASSWORD}, "CA_REFERENCE_INVALID"),
    ({**GOOD, "ca_file": "/etc/ssl/ca.pem"}, {"password": PASSWORD}, "CA_REFERENCE_INVALID"),
    ({**GOOD, "ca_file": 5}, {"password": PASSWORD}, "CA_REFERENCE_INVALID"),
])
def test_invalid_configuration_is_refused_before_any_network_step(tmp_path, settings, secrets, code):
    tester, fake, net = make(tmp_path=tmp_path)
    result = tester.run("anzma.ebo-ews", settings, secrets)
    assert (result["ok"], result["code"], result["failed_stage"]) == (False, code, "configuration")
    assert net.tcp_calls == [] and fake.calls == 0
    assert PASSWORD not in json.dumps(result)


def test_unknown_adapter_and_malformed_requests(tmp_path):
    tester, _, _ = make(tmp_path=tmp_path)
    assert tester.run("anzma.nope", {}, {})["code"] == "CONNECTOR_UNAVAILABLE"
    assert tester.run("anzma.nope", {}, {})["category"] == "unsupported"
    for adapter, settings, secrets in ((5, {}, {}), ("anzma.ebo-ews", [], {}), ("anzma.ebo-ews", {}, "x")):
        assert tester.run(adapter, settings, secrets)["code"] == "REQUEST_INVALID"


def test_reference_adapter_without_a_probe_is_unsupported_not_tested_blind(tmp_path):
    from connectors.reference_rest.registration import registration as ref
    registry = ConnectorRegistry()
    registry.register(ref())
    tester = ConnectionTester(registry, DestinationPolicy(["x.test"]), ca_dir=str(tmp_path))
    result = tester.run("anzma.reference-rest", {}, {})
    assert result["ok"] is False and result["category"] in ("configuration", "unsupported")


# ------------------------------------------------------------------------------------------------ SSRF / destination policy
def test_destination_must_be_on_the_allow_list(tmp_path):
    tester, fake, net = make(allowed=("other.site.test",), tmp_path=tmp_path)
    result = tester.run("anzma.ebo-ews", GOOD, {"password": PASSWORD})
    assert (result["code"], result["failed_stage"], result["category"]) == ("DESTINATION_NOT_ALLOWED", "destination", "policy")
    assert net.tcp_calls == [] and fake.calls == 0


def test_an_empty_allow_list_refuses_everything(tmp_path):
    tester, _, net = make(allowed=(), tmp_path=tmp_path)
    assert tester.run("anzma.ebo-ews", GOOD, {"password": PASSWORD})["code"] == "DESTINATION_NOT_ALLOWED" and net.tcp_calls == []


@pytest.mark.parametrize("address", ["127.0.0.1", "::1", "169.254.169.254", "0.0.0.0", "224.0.0.1", "255.255.255.255", "fe80::1", "::ffff:127.0.0.1"])
def test_loopback_metadata_and_other_forbidden_addresses_are_refused_even_when_listed(tmp_path, address):
    tester, fake, net = make(allowed=("bms.site.test", "0.0.0.0/0", "::/0"), resolver=lambda h, p: [address], tmp_path=tmp_path)
    result = tester.run("anzma.ebo-ews", GOOD, {"password": PASSWORD})
    assert result["code"] == "DESTINATION_FORBIDDEN" and net.tcp_calls == [] and fake.calls == 0


def test_a_name_that_resolves_into_a_forbidden_range_is_refused_even_if_one_address_is_fine(tmp_path):
    tester, _, net = make(resolver=lambda h, p: ["10.20.1.5", "169.254.169.254"], tmp_path=tmp_path)
    assert tester.run("anzma.ebo-ews", GOOD, {"password": PASSWORD})["code"] == "DESTINATION_FORBIDDEN" and net.tcp_calls == []


def test_an_ip_literal_is_allowed_only_inside_a_listed_network(tmp_path):
    inside = {**GOOD, "base_url": "https://10.20.7.9"}
    outside = {**GOOD, "base_url": "https://10.99.7.9"}
    tester, _, _ = make(tmp_path=tmp_path)
    assert tester.run("anzma.ebo-ews", inside, {"password": PASSWORD})["ok"]
    assert tester.run("anzma.ebo-ews", outside, {"password": PASSWORD})["code"] == "DESTINATION_NOT_ALLOWED"


def test_dns_failure_is_its_own_stage(tmp_path):
    def fail(host, port):
        raise OSError("nxdomain")
    tester, _, net = make(resolver=fail, tmp_path=tmp_path)
    result = tester.run("anzma.ebo-ews", GOOD, {"password": PASSWORD})
    assert (result["code"], result["failed_stage"], result["category"]) == ("DNS_FAILED", "dns", "network") and net.tcp_calls == []


def test_loopback_is_allowed_only_with_the_explicit_development_flag():
    assert DestinationPolicy(["localhost"], resolver=lambda h, p: ["127.0.0.1"]).__class__
    with pytest.raises(Exception):
        DestinationPolicy(["localhost"], resolver=lambda h, p: ["127.0.0.1"]).resolve("localhost", 443)
    assert DestinationPolicy(["localhost"], allow_loopback=True, resolver=lambda h, p: ["127.0.0.1"]).resolve("localhost", 443) == ["127.0.0.1"]


@pytest.mark.parametrize("host", ["", "bms .test", "bms.test/path", "user@bms.test", "bms.test:443", "-bad", "a" * 300, "bms\n.test"])
def test_malformed_hosts_are_refused(host):
    with pytest.raises(Exception):
        DestinationPolicy(["0.0.0.0/0"], resolver=lambda h, p: ["10.0.0.1"]).resolve(host, 443)


def test_policy_loads_from_the_environment_and_defaults_to_refusing():
    assert DestinationPolicy.from_env({}).__dict__["_names"] == set()
    policy = DestinationPolicy.from_env({"ANZMA_CONNECTOR_ALLOWED_HOSTS": "bms.site.test, 10.0.0.0/8"})
    assert policy.resolve("10.1.2.3", 443) == ["10.1.2.3"]


def test_ca_name_pattern_is_a_plain_file_name():
    assert CA_NAME.fullmatch("site-root-ca.pem") and not CA_NAME.fullmatch("../x") and not CA_NAME.fullmatch("/abs/x") and not CA_NAME.fullmatch("a/b")


# ------------------------------------------------------------------------------------------------ other protocols
def _loopback_tester(*adapters, deadline=10.0):
    registry = ConnectorRegistry()
    for make_registration in adapters:
        registry.register(make_registration())
    policy = DestinationPolicy(["127.0.0.1"], allow_loopback=True)       # the in-process SIMULATORS listen on loopback
    return ConnectionTester(registry, policy, ca_dir="/nonexistent", deadline=deadline)


def test_bacnet_udp_has_no_tcp_tls_or_authentication_stage_simulator_only():
    from connectors.bacnet_ip.simulator import BacnetSimulator, standard_site
    sim = BacnetSimulator(standard_site()).start()
    try:
        tester = _loopback_tester(bacnet_registration)
        result = tester.run("anzma.bacnet-ip", {"device_addresses": sim.address_of(1001), "timeout_seconds": 0.5}, {})
    finally:
        sim.stop()
    assert result["ok"], result
    assert statuses(result) == {"configuration": "passed", "destination": "passed", "dns": "passed", "tcp": "not_applicable",
                                "tls": "not_applicable", "authentication": "not_applicable", "protocol": "passed", "read_service": "passed"}


def test_bacnet_silent_device_is_a_protocol_timeout_not_an_authentication_error():
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as quiet:        # a UDP port nobody answers on
        quiet.bind(("127.0.0.1", 0))
        tester = _loopback_tester(bacnet_registration)
        result = tester.run("anzma.bacnet-ip", {"device_addresses": f"127.0.0.1:{quiet.getsockname()[1]}", "timeout_seconds": 0.3}, {})
    assert not result["ok"] and result["failed_stage"] == "protocol" and result["category"] == "timeout"
    assert statuses(result)["authentication"] == "not_applicable"


def test_bacnet_rejects_broadcast_and_link_local_targets_in_configuration():
    tester = _loopback_tester(bacnet_registration)
    for address in ("255.255.255.255", "169.254.169.254", "224.0.0.1"):
        assert tester.run("anzma.bacnet-ip", {"device_addresses": address}, {})["failed_stage"] == "configuration"


def test_mqtt_cleartext_is_a_warning_and_a_wrong_password_is_an_authentication_failure_simulator_only():
    from connectors.mqtt.simulator import MqttSimulator
    sim = MqttSimulator(password="right-pass-123").start()
    try:
        tester = _loopback_tester(mqtt_registration)
        settings = {"broker": sim.address, "username": "anzma", "tls": False, "allow_cleartext": True, "timeout_seconds": 1.0}
        good = tester.run("anzma.mqtt", settings, {"password": "right-pass-123"})
        bad = tester.run("anzma.mqtt", settings, {"password": "wrong-pass-999"})
    finally:
        sim.stop()
    assert good["ok"] and good["warnings"] == ["tls"] and statuses(good)["tls"] == "warning" and statuses(good)["authentication"] == "passed"
    assert not bad["ok"] and (bad["category"], bad["failed_stage"]) == ("authentication", "authentication")
    assert "wrong-pass-999" not in json.dumps(bad) and "right-pass-123" not in json.dumps(good)


def test_mqtt_cleartext_needs_the_explicit_flag():
    tester = _loopback_tester(mqtt_registration)
    result = tester.run("anzma.mqtt", {"broker": "127.0.0.1:1883", "username": "u", "tls": False}, {"password": "pw-123456"})
    assert result["failed_stage"] == "configuration"


def test_probe_targets_and_bounded_settings_of_the_real_registrations():
    ebo = ebo_registration().probe
    (target,) = ebo.targets({"base_url": "https://h.test:8443", "user": "u", "ca_file": "/c/ca.pem"})
    assert (target.host, target.port, target.tls, target.ca_file, target.verify) == ("h.test", 8443, True, "/c/ca.pem", True)
    assert ebo.targets({"base_url": "https://h.test", "user": "u"})[0].port == 443
    bounded = ebo.bounded({"base_url": "https://h.test", "user": "u", "timeout": 300, "mapping_path": "/x", "history_recovery_path": "/y"})
    assert bounded["timeout"] == 10.0 and "mapping_path" not in bounded and "history_recovery_path" not in bounded
    mqtt = mqtt_registration().probe
    assert mqtt.targets({"broker": "b.test", "username": "u"})[0].port == 8883 and mqtt.targets({"broker": "b.test", "username": "u"})[0].tls
    assert "mapping_path" not in mqtt.bounded({"broker": "b.test", "username": "u", "mapping_path": "/x", "listen_seconds": 60})
    bac = bacnet_registration().probe
    assert [(t.host, t.port, t.transport) for t in bac.targets({"device_addresses": "10.1.1.1, 10.1.1.2:47809"})] == [
        ("10.1.1.1", 47808, "udp"), ("10.1.1.2", 47809, "udp")]
    assert bac.bounded({"device_addresses": "10.1.1.1", "timeout_seconds": 60, "retries": 5}) == {"device_addresses": "10.1.1.1",
                                                                                                    "timeout_seconds": 5.0, "retries": 1}


def test_a_stuck_adapter_is_cut_off_by_the_deadline(tmp_path):
    import threading
    release = threading.Event()

    class Stuck(FakeEws):
        def get_web_service_information(self):
            release.wait(5)

    registry = ConnectorRegistry()
    registry.register(ebo_registration(client_factory=lambda config: Stuck()))
    tester = ConnectionTester(registry, DestinationPolicy(["bms.site.test"], resolver=lambda h, p: ["10.20.1.5"]), ca_dir=str(tmp_path),
                              tcp_connect=Net().tcp, tls_handshake=Net().tls, deadline=0.3)
    (tmp_path / "site-root-ca.pem").write_text("pem")
    result = tester.run("anzma.ebo-ews", GOOD, {"password": PASSWORD})
    release.set()
    assert (result["ok"], result["code"], result["category"]) == (False, "PROBE_DEADLINE", "timeout")


def test_concurrency_is_capped(tmp_path):
    tester, _, _ = make(tmp_path=tmp_path)
    for _ in range(2):
        assert tester._slots.acquire(blocking=False)
    with pytest.raises(BusyError):
        tester.run("anzma.ebo-ews", GOOD, {"password": PASSWORD})


# ------------------------------------------------------------------------------------------------ the operator route
class _Service:
    def __init__(self, tester):
        self.connection_tester = tester

    def snapshot(self):
        return {}

    def instance_snapshot(self, i):
        return None

    def action(self, i, n):
        raise KeyError(i)


TOKEN = "t" * 40


def _post(server, body, token=TOKEN, raw=None):
    request = urllib.request.Request(f"http://127.0.0.1:{server.port}/v1/connection-tests", data=raw if raw is not None else json.dumps(body).encode(),
                                     method="POST", headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read())


def test_operator_route_requires_the_token_validates_the_body_and_never_echoes_secrets(tmp_path, caplog):
    tester, _, _ = make(tmp_path=tmp_path)
    server = OperatorServer(_Service(tester), TOKEN, "127.0.0.1", 0)
    server.start()
    try:
        body = {"adapter_id": "anzma.ebo-ews", "settings": GOOD, "secrets": {"password": PASSWORD}}
        with caplog.at_level("DEBUG"):
            status, ok = _post(server, body)
            assert status == 200 and ok["ok"] is True
            assert _post(server, body, token="x" * 40)[0] == 401
            assert _post(server, {"adapter_id": "a"})[0] == 422
            assert _post(server, None, raw=b"not json")[0] == 422
            assert _post(server, None, raw=b"x" * 20000)[0] == 413
        assert PASSWORD not in caplog.text and PASSWORD not in json.dumps(ok)
    finally:
        server.stop()


def test_operator_route_is_unavailable_without_a_tester():
    class NoTester(_Service):
        connection_tester = None
    server = OperatorServer(NoTester(None), TOKEN, "127.0.0.1", 0)
    server.start()
    try:
        assert _post(server, {"adapter_id": "a", "settings": {}, "secrets": {}})[0] == 503
    finally:
        server.stop()
