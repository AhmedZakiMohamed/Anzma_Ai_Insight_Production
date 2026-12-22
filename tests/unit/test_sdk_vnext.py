"""SDK v-next (Phase 1): capability vocabulary, adapter descriptor, error taxonomy, quality vocabulary, manifest-driven Core catalog.

All additive: the existing manifests and ``tests/unit/test_connector_sdk_contracts.py`` are unchanged and still pass.
"""
from __future__ import annotations

import copy
import json
import socket
from pathlib import Path

import pytest

from connectors.sdk import (CORE_QUALITIES, AdapterDescriptor, ConnectorFailure, ConnectorManifest, DescriptorError, ErrorCategory,
                            QualityNotSendable, UnknownCapability, UnsupportedCapability, canonical_capability, classify_exception,
                            classify_http_status, declared_names, load_descriptor, load_manifest, manifest_capabilities,
                            quality_for_core, redact_details, redact_text, require_core_quality)

REPO = Path(__file__).resolve().parents[2]
REST = REPO / "connectors" / "reference_rest"
EBO = REPO / "connectors" / "ebo_ews"


def doc(path=REST):
    return json.loads((path / "descriptor.json").read_text(encoding="utf-8"))


# ------------------------------------------------------------------------------------------------ capability vocabulary
def test_existing_manifests_still_load_unchanged_and_resolve_to_the_vocabulary():
    rest, ebo = load_manifest(REST / "manifest.json"), load_manifest(EBO / "manifest.json")
    assert rest.capabilities == ("history.events",) and ebo.capabilities == ("discovery.assets",)   # untouched on disk and on load
    assert manifest_capabilities(rest) == ("events.history",)
    assert manifest_capabilities(ebo) == ("discovery.assets",)


def test_the_legacy_alias_is_accepted_but_the_wire_spelling_is_preserved():
    assert canonical_capability("history.events") == "events.history"
    assert declared_names(load_manifest(REST / "manifest.json")) == frozenset({"history.events"})


def test_unknown_capabilities_are_refused_not_guessed():
    for bad in ("telemetry.write", "control.setpoint", "discovery", ""):
        with pytest.raises(UnknownCapability):
            canonical_capability(bad)
    base = json.loads((REST / "manifest.json").read_text())
    with pytest.raises(UnknownCapability):
        manifest_capabilities(ConnectorManifest.from_mapping({**base, "capabilities": ["history.events", "events.history"]}))
    with pytest.raises(UnknownCapability):
        declared_names(ConnectorManifest.from_mapping({**base, "capabilities": ["write.setpoint"]}))


def test_there_is_no_write_or_control_capability_in_the_vocabulary():
    from connectors.sdk import CAPABILITIES
    assert not [c for c in CAPABILITIES if c.split(".")[0] in {"write", "control", "command", "actuate"}]


def test_raw_tree_is_a_read_only_capability_with_a_keyword_only_paged_method():
    import inspect
    from connectors.sdk.capabilities import CAPABILITY_METHODS
    from connectors.bacnet_ip.connector import BacnetIpConnector
    assert CAPABILITY_METHODS["discovery.raw_tree"] == ("discover_nodes",)
    params = inspect.signature(BacnetIpConnector.discover_nodes).parameters
    assert [p for p in params if p != "self"] == ["cursor", "limit"]
    assert all(params[p].kind is inspect.Parameter.KEYWORD_ONLY for p in ("cursor", "limit")) and params["limit"].default == 100


def test_only_bacnet_and_the_reference_source_declare_raw_tree_so_far():
    for name in ("bacnet_ip", "ebo_ews", "mqtt", "reference_rest"):
        d = load_descriptor(REPO / "connectors" / name / "descriptor.json")
        assert ("discovery.raw_tree" in d.capability_names) == (name in ("bacnet_ip", "reference_rest")), name


def test_core_connector_id_is_the_validated_manifest_id():
    from app.api import connector_setup_api as api
    assert declared_names(load_manifest(REST / "manifest.json")) == frozenset({"history.events"})   # what the runtime registers in Core
    assert api.CONNECTOR_ID == load_manifest(REST / "manifest.json").id == "anzma.reference-rest"


# ---------------------------------------------------------------------------------------------------------- descriptor
def test_both_descriptors_load_and_agree_with_their_manifests():
    for path in (REST, EBO):
        d = load_descriptor(path / "descriptor.json", load_manifest(path / "manifest.json"))
        assert d.read_only and d.operation_policy == "read_only"
    assert load_descriptor(REST / "descriptor.json").capability_names == ("events.history", "discovery.raw_tree")
    ebo = load_descriptor(EBO / "descriptor.json")
    assert ebo.capability_names == ("discovery.assets", "discovery.points")   # manifest 1.0 can only say discovery.assets
    assert ebo.timestamps.availability == "unknown" and ebo.quality.availability == "unknown"   # nothing is claimed that is not known


@pytest.mark.parametrize("mutate,message", [
    (lambda d: d.update(extra=1), "fields mismatch"),
    (lambda d: d.update(operation_policy="read_write"), "read_only"),
    (lambda d: d.update(descriptor_contract="adapter-descriptor/9.9"), "descriptor_contract"),
    (lambda d: d["capabilities"][0].update(name="history.events"), "canonical"),            # alias is for manifests only
    (lambda d: d["capabilities"].append({"name": "telemetry.write", "limitations": []}), "unknown capability"),
    (lambda d: d["capabilities"].append(copy.deepcopy(d["capabilities"][0])), "duplicates"),
    (lambda d: d.update(collection_modes=["poll", "poll"]), "collection_modes"),
    (lambda d: d.update(collection_modes=["subscription"]), "poll"),
    (lambda d: d.update(max_batch_size=0), "max_batch_size"),
    (lambda d: d["timestamps"].update(availability="unavailable"), "not consistent"),       # unavailable cannot name a source
    (lambda d: d["timestamps"].update(source="adapter_clock"), "not consistent"),           # an adapter clock is not an observation time
    (lambda d: d["quality"].update(availability="provided", source="unknown"), "not consistent"),
    (lambda d: d.update(required_config=[{"name": "Base-URL", "secret": False}]), "required_config"),
    (lambda d: d.update(required_config=[{"name": "token"}]), "required_config"),
])
def test_descriptor_validation_fails_closed(mutate, message):
    d = doc()
    mutate(d)
    with pytest.raises(DescriptorError, match=message):
        AdapterDescriptor.from_mapping(d)


def test_readings_cannot_be_declared_without_source_timestamps():
    d = doc()
    d["timestamps"] = {"availability": "unknown", "source": "unknown"}     # events.history returns readings
    with pytest.raises(DescriptorError, match="timestamps"):
        AdapterDescriptor.from_mapping(d)


def test_a_subscription_needs_the_subscription_mode():
    d = doc()
    d["capabilities"] = [{"name": "events.subscription", "limitations": []}]
    with pytest.raises(DescriptorError, match="subscription collection mode"):
        AdapterDescriptor.from_mapping(d)
    d["collection_modes"] = ["subscription"]
    assert AdapterDescriptor.from_mapping(d).collection_modes == ("subscription",)


def test_descriptor_must_match_and_cover_its_manifest():
    manifest = load_manifest(REST / "manifest.json")
    d = AdapterDescriptor.from_mapping(doc())
    d.check_against(manifest)
    other = ConnectorManifest.from_mapping({**json.loads((REST / "manifest.json").read_text()), "id": "anzma.other"})
    with pytest.raises(DescriptorError, match="differ"):
        d.check_against(other)
    wider = ConnectorManifest.from_mapping({**json.loads((REST / "manifest.json").read_text()), "capabilities": ["history.events", "state.current"]})
    with pytest.raises(DescriptorError, match="state.current"):
        d.check_against(wider)


def test_unreadable_descriptor_does_not_leak_a_path_or_text(tmp_path):
    bad = tmp_path / "descriptor.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(DescriptorError) as info:
        load_descriptor(bad)
    assert str(tmp_path) not in str(info.value)


# ---------------------------------------------------------------------------------------------------------- error taxonomy
def test_taxonomy_covers_every_required_failure_kind():
    names = {c.name for c in ErrorCategory}
    assert {"AUTHENTICATION", "AUTHORIZATION", "CONNECTION", "TIMEOUT", "RATE_LIMITED", "PROTOCOL", "INVALID_SOURCE_DATA",
            "UNSUPPORTED_CAPABILITY", "MAPPING_REJECTED", "CORE_REJECTED"} <= names


@pytest.mark.parametrize("status,category", [
    (401, ErrorCategory.AUTHENTICATION), (403, ErrorCategory.AUTHORIZATION), (408, ErrorCategory.TIMEOUT), (504, ErrorCategory.TIMEOUT),
    (429, ErrorCategory.RATE_LIMITED), (501, ErrorCategory.UNSUPPORTED_CAPABILITY), (503, ErrorCategory.CONNECTION),
    (404, ErrorCategory.PROTOCOL), (500, ErrorCategory.PROTOCOL), (302, ErrorCategory.UNCLASSIFIED)])
def test_http_statuses_classify(status, category):
    assert classify_http_status(status) is category


def test_exceptions_classify_and_the_unknown_stays_unknown():
    assert classify_exception(socket.timeout()) is ErrorCategory.TIMEOUT
    assert classify_exception(ConnectionRefusedError()) is ErrorCategory.CONNECTION
    assert classify_exception(json.JSONDecodeError("x", "y", 0)) is ErrorCategory.INVALID_SOURCE_DATA
    assert classify_exception(RuntimeError("upstream returned HTTP 429")) is ErrorCategory.RATE_LIMITED
    assert classify_exception(RuntimeError("something odd")) is ErrorCategory.UNCLASSIFIED
    assert classify_exception(UnsupportedCapability("state.current")) is ErrorCategory.UNSUPPORTED_CAPABILITY


def test_retry_is_only_suggested_for_transient_categories():
    retry = {c for c in ErrorCategory if ConnectorFailure(c, "x").retryable}
    assert retry == {ErrorCategory.CONNECTION, ErrorCategory.TIMEOUT, ErrorCategory.RATE_LIMITED}
    assert ConnectorFailure(ErrorCategory.AUTHENTICATION, "x", retryable=True).retryable is True   # an adapter may override explicitly


def test_failures_keep_adapter_diagnostics_but_never_credentials():
    failure = ConnectorFailure(
        ErrorCategory.AUTHENTICATION,
        "request to https://svc:hunter2@ebo.example/api?token=abc123&x=1 failed with Authorization: Bearer abcdef123456 for point /Srv/Site/AHU-01",
        diagnostics={"http_status": 401, "operation": "GetValues", "password": "hunter2", "Authorization": "Bearer abcdef123456",
                     "note": "retry with azk_deadbeef12345", "nested": {"a": 1}, "attempt": 2},
        sensitive=("/Srv/Site/AHU-01",))
    blob = f"{failure} {failure.diagnostics}"
    for leaked in ("hunter2", "abc123", "abcdef123456", "azk_deadbeef12345", "/Srv/Site/AHU-01"):
        assert leaked not in blob
    assert failure.diagnostics["http_status"] == 401 and failure.diagnostics["operation"] == "GetValues"   # diagnostics survive
    assert failure.diagnostics["password"] == "[redacted]" and failure.diagnostics["nested"] == "<dict>"
    assert failure.category is ErrorCategory.AUTHENTICATION


def test_redaction_is_bounded_and_idempotent():
    assert len(redact_text("x" * 5000)) == 500
    once = redact_text("Bearer abcdefgh and https://u:p@h/")
    assert redact_text(once) == once
    assert redact_details(None) == {}


# ------------------------------------------------------------------------------------------------------ quality vocabulary
def test_core_qualities_equal_what_core_ingestion_accepts():
    from app.boxes.ingestion.impl.batches import QUALITY
    assert set(CORE_QUALITIES) == QUALITY
    from connectors.ebo_ews.mapping import QUALITIES
    assert tuple(QUALITIES) == CORE_QUALITIES


def test_unknown_quality_is_never_sent_and_never_becomes_good():
    for value in ("GOOD", "UNCERTAIN", "BAD"):
        assert quality_for_core(value) == value == require_core_quality(value)
    for value in ("UNKNOWN", "good", "", None, 1, "OK"):
        assert quality_for_core(value) is None
        with pytest.raises(QualityNotSendable):
            require_core_quality(value)
    from connectors.sdk import CanonicalEvent, TelemetryReading
    assert TelemetryReading("p", "2026-01-01T00:00:00Z", 1).quality == "UNKNOWN"      # SDK default is "did not say"
    assert CanonicalEvent("e", "a", "t", "2026-01-01T00:00:00Z").quality == "UNKNOWN"
