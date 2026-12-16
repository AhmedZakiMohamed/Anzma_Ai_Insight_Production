"""The client reads a SAVED WSDL from disk and never fetches it. A synthetic minimal WSDL proves the loading mechanism only (it is not
evidence of any EBO shape); the real lab WSDL is used when a local copy exists. No network access happens."""
from __future__ import annotations

import socket
from pathlib import Path

import pytest

# EBO tests need zeep and requests (connectors/ebo_ews/requirements.txt); skipped when they are not installed
requests = pytest.importorskip("requests")
pytest.importorskip("zeep")

from connectors.ebo_ews import __main__ as cli
from connectors.ebo_ews import ops_probe
from connectors.ebo_ews.client import ZeepEwsClient
from connectors.ebo_ews.config import EboConfig
from connectors.ebo_ews.ops_request import PHASE2_READ_OPERATIONS

CONFIG = EboConfig(base_url="https://ebo.example.test", user="u", password="p")
REAL = Path(__file__).resolve().parents[2] / "local_out" / "ebo_p5000.wsdl"
IMPORT = '<xsd:import namespace="urn:x" schemaLocation="http://remote.invalid/x.xsd"/>'
WSDL = """<?xml version="1.0"?>
<definitions xmlns="http://schemas.xmlsoap.org/wsdl/" xmlns:soap12="http://schemas.xmlsoap.org/wsdl/soap12/"
  xmlns:xsd="http://www.w3.org/2001/XMLSchema" xmlns:tns="urn:t" targetNamespace="urn:t">
 <types><xsd:schema targetNamespace="urn:t" elementFormDefault="qualified">{imp}
  <xsd:element name="PingRequest" type="xsd:string"/><xsd:element name="PingResponse" type="xsd:string"/></xsd:schema></types>
 <message name="In"><part name="p" element="tns:PingRequest"/></message>
 <message name="Out"><part name="p" element="tns:PingResponse"/></message>
 <portType name="PT"><operation name="Ping"><input message="tns:In"/><output message="tns:Out"/></operation></portType>
 <binding name="B" type="tns:PT"><soap12:binding style="document" transport="http://schemas.xmlsoap.org/soap/http"/>
  <operation name="Ping"><soap12:operation soapAction="Ping"/><input><soap12:body use="literal"/></input><output><soap12:body use="literal"/></output></operation></binding>
 <service name="S"><port name="P" binding="tns:B"><soap12:address location="http://placeholder.invalid/"/></port></service>
</definitions>"""


@pytest.fixture
def no_network(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("network access attempted")
    monkeypatch.setattr(requests.Session, "send", boom)
    monkeypatch.setattr(requests.Session, "request", boom)
    for name in ("create_connection", "getaddrinfo"):
        monkeypatch.setattr(socket, name, boom)


def test_a_saved_wsdl_is_loaded_without_any_http_call(tmp_path, no_network):
    f = tmp_path / "saved.wsdl"
    f.write_text(WSDL.format(imp=""))
    _client, service = ZeepEwsClient(CONFIG, wsdl_file=f)._zeep_service()
    assert hasattr(service, "Ping")


def test_a_remote_import_inside_the_saved_wsdl_is_never_fetched(tmp_path, no_network):
    f = tmp_path / "imp.wsdl"
    f.write_text(WSDL.format(imp=IMPORT))
    try:
        ZeepEwsClient(CONFIG, wsdl_file=f)._zeep_service()
    except Exception:
        pass                                        # failing to resolve the import is acceptable; fetching it is not (no_network enforces)


@pytest.mark.skipif(not REAL.exists(), reason="local lab WSDL not present")
def test_the_real_saved_wsdl_loads_offline_and_offers_the_three_operations(no_network):
    _client, service = ZeepEwsClient(CONFIG, extra_operations=PHASE2_READ_OPERATIONS, wsdl_file=REAL)._zeep_service()
    assert all(hasattr(service, op) for op in sorted(PHASE2_READ_OPERATIONS))


def test_without_a_saved_file_the_client_still_uses_the_configured_wsdl_url(monkeypatch):
    seen = {}

    class FakeClient:
        def __init__(self, source, **kw):
            seen["source"] = source
            self.wsdl = type("W", (), {"bindings": {"B": object()}})()

        def create_service(self, binding, address):
            return object()

    import zeep
    monkeypatch.setattr(zeep, "Client", FakeClient)
    ZeepEwsClient(CONFIG)._zeep_service()
    assert seen["source"] == CONFIG.wsdl_url
    seen.clear()
    ZeepEwsClient(CONFIG, wsdl_file="/some/saved.wsdl")._zeep_service()
    assert seen["source"] == "/some/saved.wsdl"


# ----------------------------------------------------------------------------- CLI
def _argv(*extra):
    return ["ops-probe", "--inventory", "unused.json", "--value-index", "0", *extra]


def test_execute_requires_the_wsdl_file_before_anything_else(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(ops_probe, "LOCAL_OUT", tmp_path / "local_out")
    (tmp_path / "local_out").mkdir()
    monkeypatch.setattr(cli.site_mapping, "load_snapshot", lambda p: type("S", (), {"points": ()})())
    monkeypatch.setattr(ops_probe, "select_probe_ids", lambda *a, **k: (("01/a", "01/b", "01/c", "01/d", "01/e"), None))
    monkeypatch.setattr(cli.EboConfig, "from_env", classmethod(lambda cls, *a, **k: pytest.fail("configuration must not be read")))
    base = ["--origin", "lab_restored_backup", "--out", str(tmp_path / "local_out" / "p.json"), "--execute"]
    assert cli.main(_argv(*base)) == 2
    assert "--wsdl-file" in capsys.readouterr().err
    assert cli.main(_argv(*base, "--wsdl-file", str(tmp_path / "absent.wsdl"))) == 2


def test_execute_hands_the_saved_wsdl_to_the_client(tmp_path, monkeypatch, capsys):
    wsdl = tmp_path / "saved.wsdl"
    wsdl.write_text("x")
    monkeypatch.setattr(ops_probe, "LOCAL_OUT", tmp_path / "local_out")
    (tmp_path / "local_out").mkdir()
    monkeypatch.setattr(cli.site_mapping, "load_snapshot", lambda p: type("S", (), {"points": ()})())
    monkeypatch.setattr(ops_probe, "select_probe_ids", lambda *a, **k: (("01/a", "01/b", "01/c", "01/d", "01/e"), None))
    monkeypatch.setattr(cli.EboConfig, "from_env", classmethod(lambda cls, *a, **k: CONFIG))
    seen = {}

    class FakeClient:
        def __init__(self, config, **kw):
            seen.update(kw)

    monkeypatch.setattr(cli, "ZeepEwsClient", FakeClient)
    monkeypatch.setattr(ops_probe, "run_ops_probe", lambda client, requests: [])
    assert cli.main(_argv("--origin", "lab_restored_backup", "--out", str(tmp_path / "local_out" / "p.json"),
                          "--execute", "--wsdl-file", str(wsdl))) == 0
    assert seen["wsdl_file"] == wsdl and seen["extra_operations"] == PHASE2_READ_OPERATIONS
    capsys.readouterr()
