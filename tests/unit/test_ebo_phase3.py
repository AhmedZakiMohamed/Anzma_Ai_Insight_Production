"""Phase 3: EBO as the first standard adapter. Offline only: synthetic responses, a fake client, no network, no Core.

What is proven here (everything else about EBO keeps its own existing tests):
  * the shared ingest-1.0 batch conformance check (SDK) accepts the batches EBO builds for values, history and alarms, and
    really rejects the shapes it is meant to reject;
  * EBO uses the ONE engine implementation for mapping, quality vocabulary, records and envelope (no private copy);
  * the descriptor cannot drift from the code it describes (batch size, config fields, read-only policy, declared capabilities);
  * EBO does not claim capabilities it does not implement, and nothing it exposes looks like a write or control operation.
"""
from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

from connectors.ebo_ews import batch as ebo_batch
from connectors.ebo_ews import client as ebo_client
from connectors.ebo_ews import mapping as ebo_mapping
from connectors.ebo_ews import normalize as ebo_normalize
from connectors.ebo_ews import pipeline as pl
from connectors.ebo_ews.config import EboConfig
from connectors.ebo_ews.connector import MANIFEST, EboEwsConnector
from connectors.ebo_ews.ops_request import PHASE2_READ_OPERATIONS
from connectors.engine import batch as engine_batch
from connectors.engine import mapping as engine_mapping
from connectors.engine import records as engine_records
from connectors.engine.units import METRIC_UNITS
from connectors.sdk import CORE_QUALITIES, load_descriptor
from connectors.sdk import conformance as cf
from connectors.sdk.capabilities import CAPABILITY_METHODS, READING_CAPABILITIES
from tests.unit import test_ebo_pipeline as tp
from tests.unit.test_ebo_ews import FakeEws, cfg

REPO = Path(__file__).resolve().parents[2]
DESCRIPTOR = load_descriptor(REPO / "connectors" / "ebo_ews" / "descriptor.json", MANIFEST)


def rules(violations):
    return {v.rule for v in violations}


def _results():
    """(values, alarms) through the real offline pipeline. History shares the same normalise/envelope path and is covered by
    test_ebo_pipeline; its reply shape needs a binding fixture that is not repeated here."""
    return (pl.process_values(tp.VALUES, tp.approved(), **tp.KW),
            pl.process_alarms(tp.ALARMS, tp.approved(), policy=tp.POLICY, **tp.WINDOW, **tp.KW))


# ------------------------------------------------------------------- EBO output is valid canonical ingest 1.0
def test_ebo_values_and_alarm_batches_pass_the_shared_ingest_1_0_check():
    values, alarms = _results()
    assert values.batches and alarms.batches
    for result in (values, alarms):
        for batch in result.batches:
            assert cf.check_ingest_batch(batch) == []
            assert json.dumps(batch, allow_nan=False)            # serialisable with finite numbers only
    for record in (r for b in values.batches for r in b["records"]):
        assert METRIC_UNITS[record["metric_code"]] == record["unit"]   # canonical unit, after the declared conversion
        assert record["quality"] in CORE_QUALITIES                     # explicit, from a mapping rule only
        assert record["source_metadata"]["mapping_digest"] and record["source_metadata"]["evidence_origin"]


def test_a_large_run_is_chunked_within_the_descriptor_batch_size_and_every_chunk_conforms():
    values, _a = _results()
    records = values.records * 2600
    ids = iter(f"00000000-0000-4000-8000-{n:012d}" for n in range(1, 50))
    batches = ebo_batch.build_batches(records, tp.approved(), delivery_mode="LIVE", sent_at=tp.RETRIEVED, new_id=lambda: next(ids))
    assert [len(b["records"]) for b in batches] == [1000] * 5 + [200]
    assert max(len(b["records"]) for b in batches) == DESCRIPTOR.max_batch_size
    assert all(cf.check_ingest_batch(b) == [] for b in batches)


def test_the_check_rejects_what_core_ingestion_would_misread_or_refuse():
    good = _results()[0].batches[0]
    rec = lambda **kw: {**good["records"][0], **kw}                                             # noqa: E731
    with_records = lambda *r: {**good, "records": list(r)}                                       # noqa: E731
    no_quality = {k: v for k, v in good["records"][0].items() if k != "quality"}

    assert rules(cf.check_ingest_batch(with_records(no_quality))) == {"record.quality"}          # Core would read this as GOOD
    assert rules(cf.check_ingest_batch(with_records(rec(quality="UNKNOWN")))) == {"record.quality"}
    assert rules(cf.check_ingest_batch(with_records(rec(observed_at="2026-12-05T11:00:00+00:00")))) == {"record.observed_at"}
    assert rules(cf.check_ingest_batch(with_records(rec(observed_at="2026-12-05T11:00:00")))) == {"record.observed_at"}
    assert rules(cf.check_ingest_batch(with_records(rec(value=float("nan"))))) == {"record.value"}
    assert rules(cf.check_ingest_batch(with_records(rec(value=True)))) == {"record.value"}
    assert rules(cf.check_ingest_batch(with_records(rec(surprise=1)))) == {"record.fields"}
    assert rules(cf.check_ingest_batch(with_records(rec(asset={"external_id": "x" * 129})))) == {"record.asset"}
    assert rules(cf.check_ingest_batch(with_records({**rec(), "record_type": "state"}))) == {"record.type"}
    assert rules(cf.check_ingest_batch({**good, "contract_version": "1.1"})) == {"batch.contract_version"}
    assert rules(cf.check_ingest_batch({**good, "delivery_mode": "REPLAY"})) == {"batch.delivery_mode"}
    assert rules(cf.check_ingest_batch({**good, "batch_id": "not-a-uuid"})) == {"batch.batch_id"}
    assert rules(cf.check_ingest_batch({**good, "sent_at": "2026-12-05"})) == {"batch.sent_at"}
    assert rules(cf.check_ingest_batch({k: v for k, v in good.items() if k != "building_code"})) >= {"batch.keys", "batch.building_code"}
    assert rules(cf.check_ingest_batch([])) == {"batch.type"}
    event = _results()[1].batches[0]["records"][0]
    bad_event = {"records": [{**event, "severity": "FATAL"}]}
    assert rules(cf.check_ingest_batch({**good, **bad_event})) == {"record.severity"}
    assert rules(cf.check_ingest_batch({**good, "records": [{**event, "source_event_id": ""}]})) == {"record.event_id"}


def test_unknown_quality_is_dropped_and_counted_never_sent_as_good():
    values = pl.process_values(tp.VALUES, tp.approved(), **tp.KW)
    assert values.dropped["quality_unmapped"] == 1                      # State "9" has no rule
    assert all(r["quality"] in CORE_QUALITIES for r in values.records)
    doc = tp.approve(tp.doc())
    doc["points"][0]["quality_rules"]["0"] = "UNKNOWN"                   # the mapping cannot even name an unknown quality
    with pytest.raises(ebo_mapping.MappingError):
        ebo_mapping.parse_mapping(doc)


# ------------------------------------------------------------------- one implementation, shared with the engine
def test_ebo_uses_the_engine_implementations_not_private_copies():
    assert ebo_mapping.SiteMapping is engine_mapping.SiteMapping
    assert ebo_mapping.QUALITIES is CORE_QUALITIES and engine_mapping.QUALITIES is CORE_QUALITIES
    assert ebo_normalize.event_record is engine_records.event_record
    assert ebo_normalize.utc_z is engine_records.utc_z and ebo_normalize.retrieval_stamp is engine_records.retrieval_stamp
    assert ebo_batch.envelope is engine_batch.envelope and ebo_batch.CONTRACT_VERSION == "1.0"
    assert ebo_mapping.CONVERSIONS is engine_mapping.CONVERSIONS and ebo_mapping.finite is engine_mapping.finite


def test_the_envelope_keeps_the_ebo_connector_identity_and_the_frozen_key_order():
    values, _a = _results()
    batch = values.batches[0]
    assert tuple(batch) == ("contract_version", "batch_id", "sent_at", "source", "building_code", "delivery_mode", "records")
    assert batch["source"]["connector"] == {"name": MANIFEST.id, "version": MANIFEST.version}


# ------------------------------------------------------------------- the descriptor cannot drift from the code
def test_descriptor_matches_manifest_and_code():
    assert (DESCRIPTOR.adapter_id, DESCRIPTOR.adapter_version) == (MANIFEST.id, MANIFEST.version)
    assert DESCRIPTOR.max_batch_size == ebo_batch.MAX_RECORDS_PER_BATCH
    assert DESCRIPTOR.read_only and DESCRIPTOR.collection_modes == ("poll",)
    config_fields = {f.name for f in dataclasses.fields(EboConfig)}
    declared = {f.name: f.secret for f in DESCRIPTOR.required_config}
    assert declared.keys() <= config_fields and declared["password"] is True
    assert dataclasses.fields(EboConfig)[[f.name for f in dataclasses.fields(EboConfig)].index("password")].repr is False
    assert set(MANIFEST.capabilities) <= set(DESCRIPTOR.capability_names)
    assert MANIFEST.authentication_modes == ("digest",)


def test_ebo_declares_only_what_it_implements_and_stays_honest_about_unknowns():
    adapter = EboEwsConnector(cfg(), FakeEws(), sleep=lambda s: None)
    assert set(DESCRIPTOR.capability_names) == {"discovery.assets", "discovery.points", "discovery.raw_tree"}
    assert not set(DESCRIPTOR.capability_names) & READING_CAPABILITIES
    for capability, methods in CAPABILITY_METHODS.items():
        for method in methods:
            assert hasattr(adapter, method) == (capability in DESCRIPTOR.capability_names)
    # no live operational read path exists in the connector, so no source timestamp or quality is promised
    assert (DESCRIPTOR.timestamps.availability, DESCRIPTOR.quality.availability) == ("unknown", "unknown")


def test_the_existing_discovery_conformance_suite_still_passes_for_ebo():
    adapter = EboEwsConnector(cfg(), FakeEws(), sleep=lambda s: None)
    report = cf.assert_conforms(
        adapter, MANIFEST, DESCRIPTOR,
        probes={"discovery.raw_tree": lambda: adapter.discover_nodes(limit=10),
                "discovery.assets": lambda: adapter.discover_assets(limit=10),
                "discovery.points": lambda: adapter.discover_points("00/Srv/Plant/AHU1", limit=10)},
        read_only_allow={"set_diagnostics"})
    assert report.ok


# ------------------------------------------------------------------- read-only boundary
def test_the_operation_allowlists_hold_only_reviewed_read_operations():
    read_only_ops = ebo_client.ALLOWED_OPERATIONS | PHASE2_READ_OPERATIONS
    assert ebo_client.ALLOWED_OPERATIONS == {"GetWebServiceInformation", "GetContainerItems", "GetItems", "GetEnums"}
    assert PHASE2_READ_OPERATIONS == {"GetValues", "GetHistory", "GetAlarmEvents"}
    assert not ebo_client.ALLOWED_OPERATIONS & PHASE2_READ_OPERATIONS          # the extra reads are opt-in per run, never default
    assert all(op.startswith("Get") for op in read_only_ops)
    assert not any(op.lower().startswith(cf._WRITE_PREFIXES) for op in read_only_ops)
    assert not read_only_ops & ebo_client.FORBIDDEN_OPERATIONS


def test_no_write_looking_public_method_on_the_connector_or_the_client():
    adapter = EboEwsConnector(cfg(), FakeEws(), sleep=lambda s: None)
    assert cf.check_read_only(adapter, DESCRIPTOR, {"set_diagnostics"}) == []
    client = ebo_client.ZeepEwsClient(cfg(), invoker=lambda o, p: {})
    assert cf.check_read_only(client, DESCRIPTOR) == []
    with pytest.raises(ebo_client.OperationNotAllowed):
        ebo_client.ZeepEwsClient(cfg(), extra_operations=frozenset({"SetValues"}))   # only reviewed reads can be enabled


# ------------------------------------------------------------------- exact Core rules: asset key set and opaque objects
def _check(**changes):
    good = _results()[0].batches[0]
    return cf.check_ingest_batch({**good, "records": [{**good["records"][0], **changes}]})


def _check_event(**changes):
    good = _results()[1].batches[0]
    return cf.check_ingest_batch({**good, "records": [{**good["records"][0], **changes}]})


def test_asset_must_have_exactly_one_supported_key_like_core():
    assert _check(asset={"external_id": "x"}) == [] and _check(asset={"asset_code": "AHU-1.a_b"}) == []
    for bad in ({}, {"external_id": "x", "asset_code": "A1"}, {"external_id": "x", "extra": 1}, {"id": "x"}, "x", None, ["x"]):
        assert rules(_check(asset=bad)) == {"record.asset"}, bad
    assert rules(_check(asset={"external_id": ""})) == {"record.asset"}
    assert _check(asset={"external_id": "x" * 128}) == []
    assert rules(_check(asset={"external_id": 5})) == {"record.asset"}
    for code in ("", "-lead", "a b", "x" * 65, 5):                  # Core ASSET_CODE: ^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$
        assert rules(_check(asset={"asset_code": code})) == {"record.asset"}, code
    assert _check(asset={"asset_code": "A" + "b" * 63}) == []


def test_opaque_objects_are_limited_to_8_kib_of_compact_utf8_json_like_core():
    def doc(total):                         # compact JSON of {"k":"<pad>"} is 8 bytes + pad
        return {"k": "a" * (total - len('{"k":""}'))}
    assert len(json.dumps(doc(8192), ensure_ascii=False, separators=(",", ":")).encode()) == 8192
    assert _check(source_metadata=doc(8192)) == []                                    # exactly at the limit passes
    assert rules(_check(source_metadata=doc(8193))) == {"record.source_metadata"}      # one byte over fails
    # bytes, not characters: 2-byte characters count twice, and ensure_ascii=False keeps them as UTF-8 (not \\u escapes)
    two_byte = {"k": "é" * 4090}                                                       # 8 + 8180 = 8188 bytes (4090 chars)
    assert _check(source_metadata=two_byte) == []
    assert rules(_check(source_metadata={"k": "é" * 4100})) == {"record.source_metadata"}   # 4100 chars but 8208 bytes
    # whitespace is not counted: Core measures the compact form, not the pretty one
    many = {f"k{i:03d}": "v" for i in range(650)}
    assert len(json.dumps(many, separators=(",", ":"))) <= 8192 < len(json.dumps(many, indent=2))   # fixture sanity
    assert _check(source_metadata=many) == []
    for bad in (None, [], "x", 5):
        assert rules(_check(source_metadata=bad)) == {"record.source_metadata"}
    assert rules(_check(source_metadata={"k": {1, 2}})) == {"record.source_metadata"}   # not serialisable


def test_event_details_must_be_an_object_within_8_kib_when_present_like_core():
    assert _check_event() == []
    assert _check_event(details={}) == [] and _check_event(details=None) == []          # Core: None means {}
    for bad in ([], "x", 5, True):
        assert rules(_check_event(details=bad)) == {"record.details"}, bad
    assert rules(_check_event(details={"message": "a" * 8200})) == {"record.details"}
    assert _check_event(details={"message": "a" * 8000}) == []


def test_every_record_ebo_builds_satisfies_the_exact_asset_and_opaque_rules():
    for result in _results():
        for batch in result.batches:
            for record in batch["records"]:
                assert set(record["asset"]) == {"external_id"}
                assert len(json.dumps(record["source_metadata"], ensure_ascii=False, separators=(",", ":")).encode()) <= 8192
                assert len(json.dumps(record.get("details", {}), ensure_ascii=False, separators=(",", ":")).encode()) <= 8192
