"""P7-2 first slice, D1: cross-adapter secret canary sweep.

Unique CANARY values are planted as every credential the runtime handles: the MQTT password, the REST token, the EBO password, the Core API key and
the operator token (plus a payload canary inside telemetry). All four registered adapters run together through the REAL runtime service (files,
secret files, operator HTTP surface, state file) against hostile doubles that echo credentials back in their error replies. After each scenario the
test collects every observable output and asserts that no canary (or its URL-encoded / base64 form) appears anywhere:

  every log record (all loggers, DEBUG, with exception text) | stdout and stderr of the process | every operator response (also for forged requests)
  | the in-memory instance status including stored error messages | the saved state file | reprs of the service, instances, secret stores and sink
  | everything delivered to the (fake) Core.

Evidence level: SIMULATOR/OFFLINE, loopback only. NOT covered (and so NOT claimed): the real EBO SOAP client against a real server, any real vendor
error text, core dumps and process memory, and secrets in places outside this process (container inspection, backups).
"""
import base64
import json
import logging
import os
import urllib.parse
from http.server import BaseHTTPRequestHandler
from unittest.mock import patch

import pytest

from connectors.bacnet_ip.registration import registration as bacnet_registration
from connectors.bacnet_ip.simulator import BacnetSimulator, standard_site
from connectors.ebo_ews.client import AuthenticationFailed, EwsError
from connectors.ebo_ews.registration import registration as ebo_registration
from connectors.mqtt.registration import registration as mqtt_registration
from connectors.mqtt.simulator import MqttSimulator
from connectors.reference_rest import server as rest_server
from connectors.reference_rest.registration import registration as rest_registration
from connectors.runtime import ConnectorRegistry, HttpCoreSink
from connectors.runtime.secret_files import FileSecretStore
from connectors.runtime.service import RuntimeService
from tests.fixtures.service_support import call, instance_doc, make_dirs, wait_for, write_instance, write_secret
from tests.unit.test_bacnet_runtime_flow import AHU as BAC_AHU, mapping_doc as bac_mapping
from tests.unit.test_ebo_ews import FakeEws
from tests.unit.test_mqtt_runtime_flow import mapping_doc as mq_mapping, point as mq_point, payload as mq_payload
from tests.unit.test_runtime_integration_offline import LOOKBACK, FakeCore, serve

pytestmark = pytest.mark.skipif(os.name == "nt", reason="POSIX file locking and modes (Linux only)")

MQTT_PW = "CANARY-MQTT-PASSWORD-a1b2c3d4"
REST_TOKEN = "CANARY-REST-TOKEN-d4e5f6a7"
EBO_PW = "CANARY-EBO-PASSWORD-g7h8i9j0"
CORE_KEY = "CANARY-CORE-API-KEY-j0k1l2m3"
OPERATOR = "CANARY-OPERATOR-TOKEN-m3n4o5p6-xxxxxxxx"
PAYLOAD = "CANARY-PAYLOAD-TEXT-p6q7r8s9"
SECRETS = (MQTT_PW, REST_TOKEN, EBO_PW, CORE_KEY, OPERATOR)
ALL = SECRETS + (PAYLOAD,)


def forms(value):
    return {value, urllib.parse.quote(value, safe=""), base64.b64encode(value.encode()).decode(), base64.b64encode(value.encode()).decode().rstrip("="),
            value.lower(), value.upper()}


def leaks(text, canaries=ALL):
    found = set()
    for canary in canaries:
        for form in forms(canary):
            if form in text:
                found.add(canary)
    if "CANARY-" in text.upper():
        found.add("CANARY-*")
    return sorted(found)


# ----------------------------------------------------------------------------------------------------------------- hostile doubles
def _send(handler, status, body, headers=()):
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    handler.send_response(status)
    for k, v in headers:
        handler.send_header(k, v)
    handler.send_header("Content-Length", str(len(raw)))
    handler.end_headers()
    handler.wfile.write(raw)


def _echo(handler, body=b""):
    return {"authorization": handler.headers.get("Authorization"), "path": handler.path, "host": handler.headers.get("Host"),
            "body_prefix": body[:300].decode("utf-8", "replace")}


class EchoVendor(BaseHTTPRequestHandler):
    """A vendor that answers every GET with a failure and ECHOES the credentials it was sent (a classic leak source)."""
    mode = "401"

    def do_GET(self):
        echo = _echo(self)
        mode = type(self).mode
        if mode == "401":
            return _send(self, 401, {"error": "unauthorized", "echo": echo})
        if mode == "500":
            return _send(self, 500, {"error": "internal", "echo": echo})
        if mode == "garbage":
            return _send(self, 200, b"<html>not json " + json.dumps(echo).encode())
        return _send(self, 302, b"", [("Location", "http://127.0.0.1:9/?k=" + str(echo["authorization"]))])

    def log_message(self, *a):
        pass


class EchoCore(FakeCore):
    echo_mode = "ok"

    def do_POST(self):
        if type(self).echo_mode == "ok":
            return super().do_POST()
        body = self.rfile.read(int(self.headers["Content-Length"]))
        echo = _echo(self, body)
        mode = type(self).echo_mode
        if mode == "401":
            return _send(self, 401, {"detail": echo})
        if mode == "500":
            return _send(self, 503, {"detail": echo})
        return _send(self, 200, b"<html>" + json.dumps(echo).encode())


class LeakyEws(FakeEws):
    """EBO client double whose errors carry credentials (as a careless library or vendor text could)."""
    mode = "ok"

    def get_web_service_information(self):
        if LeakyEws.mode == "auth":
            raise AuthenticationFailed(f"rejected user=u password={EBO_PW} url=https://u:{EBO_PW}@ebo.example/EcoStruxure")
        if LeakyEws.mode == "error":
            raise EwsError(f"HTTP 500 from https://u:{EBO_PW}@ebo.example, Authorization: Digest response={EBO_PW}")
        return super().get_web_service_information()


# ------------------------------------------------------------------------------------------------------------------------------ rig
@pytest.fixture
def rig(tmp_path, caplog, capfd):
    caplog.set_level(logging.DEBUG)
    made, state = [], {}
    FakeCore.batches, FakeCore.mode, FakeCore.auth = [], "ok", []
    EchoCore.echo_mode = "ok"
    LeakyEws.mode = "ok"

    def run(*, vendor="ok", core="ok", ebo="ok", mqtt_password=MQTT_PW, rest_token=REST_TOKEN, mapping_approved=True, broken_ebo_factory=False):
        dirs = make_dirs(tmp_path)
        for ref, value in (("mq-pass", mqtt_password), ("rest-tok", rest_token), ("ebo-pass", EBO_PW)):
            write_secret(dirs["secrets"], ref, value)
        mq_sim = MqttSimulator(retained={"site/a": mq_payload(21.5), "site/b": json.dumps({"value": PAYLOAD, "timestamp": "2026-12-14T11:59:30Z", "state": "ok"}).encode()},
                               password=MQTT_PW if vendor == "ok" or mqtt_password == MQTT_PW else MQTT_PW + "-server").start()
        bac_sim = BacnetSimulator(standard_site()).start()
        core_httpd, core_url = serve(EchoCore)
        EchoCore.echo_mode = core
        LeakyEws.mode = ebo
        if vendor == "ok":
            env_token = REST_TOKEN
            vendor_httpd, vendor_url = serve(rest_server.Handler)
        else:
            env_token = REST_TOKEN
            EchoVendor.mode = vendor
            vendor_httpd, vendor_url = serve(EchoVendor)
        made.extend([mq_sim.stop, bac_sim.stop, lambda: (core_httpd.shutdown(), core_httpd.server_close()),
                     lambda: (vendor_httpd.shutdown(), vendor_httpd.server_close())])
        mq_map, bac_map = os.path.join(dirs["config"], "mq-map.json"), os.path.join(dirs["config"], "bac-map.json")
        json.dump(mq_mapping("mq-1", [mq_point("site/a", "ahu-1", "temperature", "C", "identity_C"), mq_point("site/b", "ahu-2", "temperature", "C", "identity_C")],
                             approved=mapping_approved), open(mq_map, "w"))
        json.dump(bac_mapping("bac-1", BAC_AHU[:2], approved=mapping_approved), open(bac_map, "w"))
        bac_address = bac_sim.address_of(1001) if vendor == "ok" else "127.0.0.1:1"
        write_instance(dirs["config"], "mq-1", instance_doc("mq-1", "anzma.mqtt", {
            "broker": mq_sim.address, "username": "anzma", "tls": False, "allow_cleartext": True, "listen_seconds": 0.5, "timeout_seconds": 1.0,
            "mapping_path": mq_map}, {"password": "mq-pass"}, interval_seconds=1))
        write_instance(dirs["config"], "bac-1", instance_doc("bac-1", "anzma.bacnet-ip", {
            "device_addresses": bac_address, "timeout_seconds": 0.3, "retries": 0, "mapping_path": bac_map}, {}, interval_seconds=1))
        write_instance(dirs["config"], "rest-1", instance_doc("rest-1", "anzma.reference-rest", {
            "base_url": vendor_url, "source_code": "src-a", "building_code": "MAIN-TOWER", "lookback_seconds": LOOKBACK,
            "state_path": os.path.join(dirs["state"], "rest.sqlite3"), "timeout_seconds": 2.0}, {"token": "rest-tok"}, interval_seconds=1))
        write_instance(dirs["config"], "ebo-1", instance_doc("ebo-1", "anzma.ebo-ews", {"base_url": "https://ebo.example", "user": "u"},
                                                             {"password": "ebo-pass"}, interval_seconds=1))
        registry = ConnectorRegistry()
        for reg in (mqtt_registration(), bacnet_registration(), rest_registration(),
                    ebo_registration(client_factory=(lambda config: (_ for _ in ()).throw(RuntimeError(f"cannot build client with {EBO_PW}")))
                                     if broken_ebo_factory else (lambda config: LeakyEws()))):
            registry.register(reg)
        secrets = FileSecretStore(dirs["secrets"])
        service = RuntimeService(dirs["config"], dirs["state"], registry, secrets, HttpCoreSink(core_url, CORE_KEY), operator_token=OPERATOR,
                                 poll_seconds=0.05, save_seconds=0.05)
        state.update(service=service, dirs=dirs, secrets=secrets)
        with patch.dict(os.environ, {"REFERENCE_API_TOKEN": env_token}):
            service.start()
            wait_for(lambda: all(i["state"] in ("FAILED", "STOPPED") or i["runs"] >= 1 for i in service.snapshot()["instances"]), timeout=20)
            return observe(service, dirs, secrets, caplog, capfd)

    def observe(service, dirs, secrets, caplog, capfd):
        parts = []
        ids = [i["instance_id"] for i in service.snapshot()["instances"]]
        parts.append(json.dumps(service.engine.statuses(), default=str))   # FIRST, before any action: reset and start clear the stored error
        plan = [("GET", "/v1/instances"), ("GET", f"/v1/instances/{OPERATOR}"), ("GET", "/v1/instances/nope"), ("POST", f"/v1/instances/{OPERATOR}/stop")]
        for i in ids:
            plan += [("GET", f"/v1/instances/{i}"), ("POST", f"/v1/instances/{i}/test-connection"), ("POST", f"/v1/instances/{i}/stop"),
                     ("POST", f"/v1/instances/{i}/reset"), ("POST", f"/v1/instances/{i}/start")]
        for method, path in plan:
            parts.append(call(service, method, path, token=OPERATOR, body=b"" if method == "POST" else None)[2])
        for token in ("x" * 40, OPERATOR + "x", None):                                       # forged and near-miss credentials
            parts.append(call(service, "GET", "/v1/instances", token=token)[2])
        parts.append(json.dumps(service.engine.statuses(), default=str))                      # the in-memory status, stored error messages included
        for i in ids:
            for fn in (service.engine.health, service.engine.test_connection):
                try:
                    parts.append(json.dumps(fn(i), default=str))
                except Exception as exc:    # noqa: BLE001 - what the engine would show a caller
                    parts.append(repr(exc) + str(exc))
        parts.append(repr(service) + repr(secrets) + repr(service.engine._sink) + repr(service.engine) + "".join(repr(service.engine._get(i)) for i in ids)
                     + "".join(repr(service.engine._get(i).config) for i in ids))
        service.shutdown()
        parts.append(open(os.path.join(dirs["state"], "state.json")).read())
        parts.append(json.dumps(FakeCore.batches))
        for record in caplog.records:
            text = record.getMessage() + (record.exc_text or "")
            if record.exc_info:
                text += logging.Formatter().formatException(record.exc_info)
            parts.append(text)
        out = capfd.readouterr()
        parts.append(out.out + out.err)
        return "\n".join(parts)
    state["run"] = run
    yield run
    service = state.get("service")
    if service:
        service.shutdown()
    for stop in made:
        try:
            stop()
        except Exception:    # noqa: BLE001
            pass


SCENARIOS = {
    "healthy": dict(),
    "vendors-fail-401": dict(vendor="401", mqtt_password="wrong-" + MQTT_PW[:4], ebo="auth"),
    "vendors-fail-500": dict(vendor="500", ebo="error"),
    "vendors-answer-garbage": dict(vendor="garbage", ebo="error"),
    "vendors-redirect": dict(vendor="redirect", ebo="auth"),
    "core-rejects-401": dict(core="401"),
    "core-down-500": dict(core="500"),
    "core-answers-garbage": dict(core="garbage"),
    "unapproved-mapping-and-unbuildable-ebo": dict(mapping_approved=False, broken_ebo_factory=True),
}


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_no_canary_appears_in_any_observable_output(rig, name):
    observed = rig(**SCENARIOS[name])
    assert len(observed) > 2000                                                       # the collection really gathered something
    assert leaks(observed) == [], f"scenario {name} leaked"


def test_the_healthy_scenario_really_exercised_every_adapter_and_delivered_to_core(rig):
    observed = rig(**SCENARIOS["healthy"])
    assert FakeCore.batches, "nothing reached the fake Core"
    assert {b["source"]["connector"]["name"] for b in FakeCore.batches} >= {"anzma.mqtt", "anzma.bacnet-ip"}
    assert "anzma.ebo-ews" in observed and "anzma.reference-rest" in observed and set(FakeCore.auth) == {"Bearer " + CORE_KEY}


def test_the_failing_scenarios_really_stored_errors_so_the_error_paths_were_exercised(rig):
    """The raw in-memory status (captured before any operator action) must hold stored error messages in the failing scenarios, otherwise the sweep
    would be checking nothing."""
    observed = rig(**SCENARIOS["core-rejects-401"])
    assert "Core ingestion returned HTTP 401" in observed                       # the Core delivery failure text reached the stored error
    observed = rig(**SCENARIOS["vendors-fail-401"])
    assert "AUTHENTICATION" in observed and '"state": "FAILED"' in observed


# --------------------------------------------------------------------------------------------- the detector itself must be able to fail
def test_the_detector_finds_a_planted_leak_in_each_kind_of_output(caplog, capfd):
    caplog.set_level(logging.DEBUG)
    logging.getLogger("anzma.test").error("login failed for token=%s", REST_TOKEN)
    assert REST_TOKEN in leaks("\n".join(r.getMessage() for r in caplog.records))                       # a log record
    assert CORE_KEY in leaks(json.dumps({"last_error": {"message": f"x {urllib.parse.quote(CORE_KEY, safe='')}"}}))   # URL-encoded
    assert MQTT_PW in leaks(base64.b64encode(MQTT_PW.encode()).decode())                                  # base64
    assert OPERATOR in leaks("tail " + OPERATOR.lower())                                                  # case-folded
    assert leaks("something CANARY-UNKNOWN-1") == ["CANARY-*"] and leaks("clean text") == []              # any canary-looking text, and no false alarm
    print("stdout leak " + EBO_PW)
    assert EBO_PW in leaks(capfd.readouterr().out)                                                        # process output


def test_a_secret_that_reaches_the_stored_error_is_masked_by_the_lifecycle_and_hidden_by_the_surface(rig):
    """The unbuildable-EBO scenario raises an error that CONTAINS the real password during initialisation: it must be masked ('[redacted]') in the
    in-memory status and absent from the operator view and logs."""
    observed = rig(**SCENARIOS["unapproved-mapping-and-unbuildable-ebo"])
    assert "[redacted]" in observed and leaks(observed) == []
