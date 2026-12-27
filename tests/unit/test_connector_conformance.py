"""Adapter conformance suite (Phase 1): the reusable checks in ``connectors/sdk/conformance.py`` applied to the two real adapters,
plus deliberately non-conforming adapters proving each rule actually fires. Offline: a loopback fixture server and a fake EWS client.
"""
from __future__ import annotations

import os
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import pytest

from connectors.ebo_ews.client import (AuthenticationFailed, EwsSchemaMismatch, EwsTimeout, EwsTransportError,
                                       OperationNotAllowed)
from connectors.ebo_ews.connector import MANIFEST as EBO_MANIFEST
from connectors.ebo_ews.connector import EboEwsConnector
from connectors.reference_rest import connector as rest, server
from connectors.sdk import (CanonicalEvent, ConnectionTest, ConnectorFailure, ConnectorHealth, ErrorCategory, ExternalAsset,
                            Page, StateObservation, TelemetryReading, UnsupportedCapability, load_descriptor,
                            load_manifest)
from connectors.sdk import conformance as cf
from tests.unit.test_ebo_ews import FakeEws, cfg

REPO = Path(__file__).resolve().parents[2]
TOKEN = "conformance-secret-token"
WINDOW = ("2026-11-01T00:00:00Z", "2026-11-07T00:00:00Z")


@pytest.fixture()
def rest_url():
    with patch.dict(os.environ, {"REFERENCE_API_TOKEN": TOKEN}):
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{httpd.server_port}"
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=2)


def rules(violations):
    return {v.rule for v in violations}


# ------------------------------------------------------------------------------------------------ the real adapters conform
def test_reference_rest_conforms(rest_url):
    adapter = rest.ReferenceRESTConnector(rest_url, TOKEN, retries=0)
    bad = rest.ReferenceRESTConnector(rest_url, "wrong-" + TOKEN, retries=0)

    def http_error():
        try:
            bad.read_events(*WINDOW, limit=1)
        except rest.ConnectorError as exc:
            return exc

    manifest = load_manifest(REPO / "connectors" / "reference_rest" / "manifest.json")
    report = cf.assert_conforms(
        adapter, manifest, load_descriptor(REPO / "connectors" / "reference_rest" / "descriptor.json", manifest),
        probes={"events.history": lambda: adapter.read_events(*WINDOW, limit=5), "discovery.raw_tree": lambda: adapter.discover_nodes(limit=5)},
        error_cases={"wrong token": (http_error(), ErrorCategory.AUTHENTICATION)}, secrets=(TOKEN, "wrong-" + TOKEN))
    assert report.ok and len(report.checked) == 8


def test_ebo_conforms():
    fake = FakeEws()
    adapter = EboEwsConnector(cfg(), fake, sleep=lambda s: None)
    descriptor = load_descriptor(REPO / "connectors" / "ebo_ews" / "descriptor.json", EBO_MANIFEST)
    errors = {"auth": (AuthenticationFailed("x"), ErrorCategory.AUTHENTICATION), "timeout": (EwsTimeout(), ErrorCategory.TIMEOUT),
              "transport": (EwsTransportError("x"), ErrorCategory.CONNECTION), "schema": (EwsSchemaMismatch("x"), ErrorCategory.PROTOCOL),
              "forbidden op": (OperationNotAllowed("x"), ErrorCategory.UNSUPPORTED_CAPABILITY)}
    cf.assert_conforms(
        adapter, EBO_MANIFEST, descriptor,
        probes={"discovery.raw_tree": lambda: adapter.discover_nodes(limit=10),
                "discovery.assets": lambda: adapter.discover_assets(limit=10),
                "discovery.points": lambda: adapter.discover_points("00/Srv/Plant/AHU1", limit=10)},
        error_cases=errors, read_only_allow={"set_diagnostics"})   # set_diagnostics attaches a passive recorder; it sends nothing


# --------------------------------------------------------------------------------- the rules fire on non-conforming adapters
class _Base:
    """A minimal lifecycle-only adapter; subclasses add what each test needs."""
    manifest = load_manifest(REPO / "connectors" / "reference_rest" / "manifest.json")

    def test_connection(self):
        return ConnectionTest(True, "2026-01-01T00:00:00Z", ())

    def health(self):
        return ConnectorHealth("UNKNOWN", "2026-01-01T00:00:00Z")


def descriptor(*caps, quality=("unknown", "unknown"), timestamps=("provided", "source_system"), modes=("poll",)):
    from connectors.sdk import AdapterDescriptor
    return AdapterDescriptor.from_mapping({
        "descriptor_contract": "adapter-descriptor/1.0", "adapter_id": "anzma.reference-rest", "adapter_version": "0.1.0",
        "capabilities": [{"name": c, "limitations": []} for c in caps], "collection_modes": list(modes),
        "timestamps": {"availability": timestamps[0], "source": timestamps[1]},
        "quality": {"availability": quality[0], "source": quality[1]}, "max_batch_size": 10, "operation_policy": "read_only",
        "required_config": []})


def test_a_declared_capability_must_be_implemented_and_an_implemented_one_must_be_declared():
    class A(_Base):
        def discover_assets(self, *, cursor=None, limit=100):
            return Page((), None, True)

    d = descriptor("events.history")
    found = cf.check_capabilities_implemented(A(), d)
    assert rules(found) == {"capability.missing", "capability.undeclared"}


def test_raw_tree_needs_discover_nodes_and_discover_nodes_needs_the_declaration():
    class WithMethod(_Base):
        def discover_nodes(self, *, cursor=None, limit=100):
            return Page((), None, True)

    assert rules(cf.check_capabilities_implemented(_Base(), descriptor("discovery.raw_tree"))) == {"capability.missing"}
    assert rules(cf.check_capabilities_implemented(WithMethod(), descriptor("events.history"))) == {"capability.missing", "capability.undeclared"}
    assert cf.check_capabilities_implemented(WithMethod(), descriptor("discovery.raw_tree")) == []


def test_an_exposed_but_undeclared_capability_must_refuse_not_return_empty():
    class Silent(_Base):
        def discover_assets(self, *, cursor=None, limit=100):
            return Page((), None, True)            # an empty page would read as "no assets" - a lie for an unsupported operation

    class Refuses(_Base):
        def discover_assets(self, *, cursor=None, limit=100):
            raise UnsupportedCapability("discovery.assets")

    class WrongError(_Base):
        def discover_assets(self, *, cursor=None, limit=100):
            raise RuntimeError("nope")

    d = descriptor("events.history")
    probe = lambda a: {"discovery.assets": lambda: a.discover_assets()}   # noqa: E731
    assert rules(cf.check_unsupported_behavior(Silent(), d, probe(Silent()))) == {"unsupported.silent"}
    assert cf.check_unsupported_behavior(Refuses(), d, probe(Refuses())) == []
    assert rules(cf.check_unsupported_behavior(WrongError(), d, probe(WrongError()))) == {"unsupported.category"}


def test_write_or_control_looking_methods_are_flagged_unless_explicitly_allowed():
    class Writer(_Base):
        def write_setpoint(self, point, value): ...
        def acknowledge_alarm(self, alarm): ...
        def read_events(self, *a, **k): ...

    d = descriptor("events.history")
    assert [v.detail.split("(")[0].split()[-1] for v in cf.check_read_only(Writer(), d)] == ["acknowledge_alarm", "write_setpoint"]
    assert cf.check_read_only(Writer(), d, allow={"write_setpoint", "acknowledge_alarm"}) == []


def test_results_must_be_the_typed_contract_objects():
    d = descriptor("discovery.assets", "events.history", "state.current")
    probes = {"discovery.assets": lambda: [ExternalAsset("a", "t")],                       # not a Page
              "events.history": lambda: Page((TelemetryReading("p", "2026-01-01T00:00:00Z", 1),), None, True),   # wrong item type
              "state.current": lambda: [StateObservation("a", "ON", "2026-01-01T00:00:00Z")]}                 # list, not tuple
    found, _ = cf.check_typed_responses(d, probes)
    assert [v.rule for v in found] == ["response.type", "response.item_type", "response.type"]
    missing, _ = cf.check_typed_responses(d, {})
    assert rules(missing) == {"response.no_probe"}


def test_quality_is_not_invented_when_the_source_does_not_provide_it():
    d = descriptor("events.history")                                   # descriptor: quality unknown
    liar = {"events.history": [CanonicalEvent("e", "a", "t", "2026-01-01T00:00:00Z", quality="GOOD")]}
    honest = {"events.history": [CanonicalEvent("e", "a", "t", "2026-01-01T00:00:00Z")]}
    assert rules(cf.check_timestamp_and_quality_honesty(d, liar)) == {"quality.honesty"}
    assert cf.check_timestamp_and_quality_honesty(d, honest) == []
    provided = descriptor("events.history", quality=("provided", "source_system"))
    assert cf.check_timestamp_and_quality_honesty(provided, liar) == []
    odd = {"events.history": [CanonicalEvent("e", "a", "t", "2026-01-01T00:00:00Z", quality="FINE")]}
    assert rules(cf.check_timestamp_and_quality_honesty(provided, odd)) == {"quality.vocabulary"}


def test_a_reading_adapter_without_source_timestamps_is_not_conformant():
    # the descriptor itself refuses this combination; conformance reports it for hand-built descriptor objects as well
    good = descriptor("events.history")
    object.__setattr__(good, "timestamps", type(good.timestamps)("unknown", "unknown"))
    assert rules(cf.check_timestamp_and_quality_honesty(good, {})) == {"timestamp.honesty"}


def test_results_that_core_ingestion_1_0_could_not_take_are_reported():
    d = descriptor("telemetry.history")
    long_id = "x" * 129
    bad = {"telemetry.history": [TelemetryReading(long_id, "2026-01-01T00:00:00Z", float("inf"), quality="UNKNOWN")]}
    assert rules(cf.check_core_compatibility(bad)) == {"core.id_length", "core.value"}
    fine = {"telemetry.history": [TelemetryReading("p", "2026-01-01T00:00:00Z", 1.5, quality="UNKNOWN")]}
    assert cf.check_core_compatibility(fine) == []      # UNKNOWN is allowed in the SDK: it is dropped later, never defaulted to GOOD


def test_error_cases_check_category_and_credential_leakage():
    leaky = ConnectorFailure(ErrorCategory.TIMEOUT, "ok")
    leaky.args = ("timed out talking to host with password hunter2",)
    found = cf.check_error_classification({"a": (RuntimeError("HTTP 401"), ErrorCategory.TIMEOUT), "b": (leaky, ErrorCategory.TIMEOUT)}, secrets=("hunter2",))
    assert sorted((v.rule, v.detail.split(":")[0]) for v in found) == [("error.category", "a"), ("error.leak", "b")]


def test_manifest_and_descriptor_disagreement_and_missing_read_only_are_reported():
    from connectors.sdk import ConnectorManifest
    import json
    manifest = load_manifest(REPO / "connectors" / "reference_rest" / "manifest.json")
    other = ConnectorManifest.from_mapping({**json.loads((REPO / "connectors" / "reference_rest" / "manifest.json").read_text()), "capabilities": ["history.events", "telemetry.history"]})
    assert "descriptor.agreement" in rules(cf.check_manifest_and_descriptor(other, descriptor("events.history")))
    assert cf.check_manifest_and_descriptor(manifest, descriptor("events.history")) == []
    unknown = ConnectorManifest.from_mapping({**json.loads((REPO / "connectors" / "reference_rest" / "manifest.json").read_text()), "capabilities": ["write.setpoint"]})
    assert "manifest.capabilities" in rules(cf.check_manifest_and_descriptor(unknown, descriptor("events.history")))


def test_subscription_probe_must_return_an_async_iterator():
    d = descriptor("events.subscription", modes=("subscription",))
    found, _ = cf.check_typed_responses(d, {"events.subscription": lambda: [1, 2]})
    assert rules(found) == {"response.type"}

    async def gen():
        yield CanonicalEvent("e", "a", "t", "2026-01-01T00:00:00Z")

    ok, _ = cf.check_typed_responses(d, {"events.subscription": lambda: gen()})
    assert ok == []
