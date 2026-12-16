"""inventory/1.1: SDK contract rules, 1.0 compatibility, version handling and the EBO 1.1 producer. Synthetic data only."""
from __future__ import annotations

import json

import pytest

from connectors.ebo_ews import inventory as inv
from connectors.ebo_ews.discovery import DiscoveryReport
from connectors.sdk import (BlockingIssue, ExternalAsset, ExternalPoint, InventorySnapshot, InventorySnapshotV11,
                            InventoryValidationError, parse_inventory_snapshot, upgrade_to_1_1)

NOW = "2026-12-14T10:00:00+00:00"
DIGEST = "sha256:" + "ab" * 32
SUB = BlockingIssue("unavailable_reference", "subordinate_server_unavailable", 68)
HIST = BlockingIssue("error_code", "INVALID_REFERENCE", 24)


def snap11(*, complete=True, issues=(), origin="lab_restored_backup", scope="local_server", local=None, site="not_assessed",
           digest=None, assets=None, points=None, **kw):
    assets = (ExternalAsset("A1", "device", "AHU", None), ExternalAsset("A2", "device", "VAV", "A1")) if assets is None else assets
    points = (ExternalPoint("P1", "A1", "float", "Temp", "degC"),) if points is None else points
    local = local or ("complete" if complete else "incomplete")
    base = dict(snapshot_id="s-1", source_code="src", connector_id="vendor.conn", connector_version="1.2.3",
                generated_at=NOW, complete=complete, evidence_origin=origin, scope=scope, local_coverage=local,
                site_coverage=site, blocking_issues=tuple(issues), assets=tuple(assets), points=tuple(points),
                evidence_digest=digest)
    return InventorySnapshotV11.build(**{**base, **kw})


# ---------------------------------------------------------------- valid shapes
def test_complete_local_snapshot_round_trips():
    s = snap11(digest=DIGEST)
    assert s.contract_version == "inventory/1.1" and s.complete and s.coverage == {"local": "complete", "site": "not_assessed"}
    assert InventorySnapshotV11.from_mapping(json.loads(json.dumps(s.to_mapping()))) == s


def test_subordinate_unavailable_is_blocking_and_rules_out_site_coverage():
    s = snap11(complete=False, issues=(SUB,), site="incomplete")
    assert not s.complete and s.blocking_issues == (SUB,)
    with pytest.raises(InventoryValidationError):          # an unavailable subordinate can never sit with a site claim
        snap11(complete=False, issues=(SUB,), scope="site_wide", site="complete")


def test_local_complete_is_representable_with_only_subordinate_issues():
    s = snap11(complete=False, issues=(SUB,), local="complete", site="incomplete")
    assert s.coverage["local"] == "complete" and not s.complete    # still blocking: complete keeps its 1.0 meaning


def test_history_errors_force_local_incomplete_and_stay_separate_from_subordinates():
    with pytest.raises(InventoryValidationError):
        snap11(complete=False, issues=(HIST,), local="complete", site="incomplete")
    with pytest.raises(InventoryValidationError):
        snap11(complete=False, issues=(SUB, HIST), local="complete", site="incomplete")
    s = snap11(complete=False, issues=(SUB, HIST), local="incomplete", site="incomplete")
    assert {(i.code, i.count) for i in s.blocking_issues} == {("subordinate_server_unavailable", 68), ("INVALID_REFERENCE", 24)}


# ---------------------------------------------------------------- rule violations
@pytest.mark.parametrize("kw", [
    dict(origin="somewhere"), dict(origin=None), dict(scope="region"), dict(local="maybe"), dict(site="yes"),
    dict(digest="sha256:short"), dict(digest="abc"),
    dict(complete=True, local="incomplete"),                                  # complete needs local complete
    dict(scope="local_server", site="complete"),                              # a local snapshot never claims the site
    dict(scope="site_wide", site="complete", complete=False, issues=(HIST,), local="incomplete"),
])
def test_invalid_combinations_are_rejected(kw):
    with pytest.raises(InventoryValidationError):
        snap11(**kw)


def test_complete_cannot_have_issues_and_incomplete_needs_one():
    with pytest.raises(InventoryValidationError):
        snap11(complete=True, issues=(SUB,))
    with pytest.raises(InventoryValidationError):
        snap11(complete=False, issues=())


def test_site_wide_complete_needs_a_complete_local_site_wide_snapshot():
    s = snap11(scope="site_wide", site="complete")
    assert s.coverage["site"] == "complete"
    with pytest.raises(InventoryValidationError):
        snap11(scope="site_wide", site="complete", complete=False, issues=(HIST,), local="incomplete")


def test_origin_is_required_not_defaulted():
    with pytest.raises(TypeError):
        InventorySnapshotV11.build(snapshot_id="s", source_code="src", connector_id="vendor.conn", connector_version="1.0.0",
                                   generated_at=NOW, complete=True, scope="local_server", local_coverage="complete",
                                   site_coverage="not_assessed")
    m = snap11().to_mapping()
    del m["evidence_origin"]
    with pytest.raises(InventoryValidationError):
        InventorySnapshotV11.from_mapping(m)


# ---------------------------------------------------------------- hash covers every new field
@pytest.mark.parametrize("change", [dict(origin="live_customer_site"), dict(digest=DIGEST), dict(scope="site_wide"),
                                    dict(site="incomplete")])
def test_hash_covers_the_new_semantic_fields(change):
    base = snap11()
    other = snap11(**change)
    assert base.content_hash != other.content_hash


def test_hash_ignores_snapshot_id_and_generated_at_like_1_0():
    assert snap11().content_hash == snap11(snapshot_id="s-2", generated_at="2026-12-15T00:00:00+00:00").content_hash


def test_tampering_is_detected_on_read():
    for field, value in (("evidence_origin", "live_customer_site"), ("complete", False),
                         ("coverage", {"local": "complete", "site": "incomplete"}), ("evidence_digest", DIGEST)):
        m = snap11().to_mapping()
        m[field] = value
        with pytest.raises(InventoryValidationError):
            InventorySnapshotV11.from_mapping(m)


def test_unknown_or_missing_fields_are_rejected():
    m = snap11().to_mapping()
    with pytest.raises(InventoryValidationError):
        InventorySnapshotV11.from_mapping({**m, "extra": 1})
    with pytest.raises(InventoryValidationError):
        InventorySnapshotV11.from_mapping({**m, "coverage": {"local": "complete"}})


def test_error_messages_never_contain_ids_or_names():
    try:
        snap11(assets=(ExternalAsset("SECRET-ID", "device", "SECRET-NAME", "MISSING-PARENT"),), points=())
    except InventoryValidationError as exc:
        assert "SECRET" not in str(exc) and "MISSING-PARENT" not in str(exc)
    else:
        pytest.fail("expected a rejection")


# ---------------------------------------------------------------- 1.0 compatibility and version handling
def _snap10(**kw):
    return InventorySnapshot.build(snapshot_id="s-1", source_code="src", connector_id="vendor.conn", connector_version="1.2.3",
                                   generated_at=NOW, complete=True, assets=(ExternalAsset("A1", "device", "AHU"),), **kw)


def test_1_0_still_builds_reads_and_keeps_its_hash():
    old = _snap10()
    assert old.contract_version == "inventory/1.0"
    assert InventorySnapshot.from_mapping(old.to_mapping()) == old
    assert not ({"evidence_origin", "scope", "coverage"} & set(old.to_mapping()))


def test_parse_dispatches_on_contract_version():
    old, new = _snap10(), snap11()
    assert parse_inventory_snapshot(old.to_mapping()) == old
    assert parse_inventory_snapshot(new.to_mapping()) == new
    with pytest.raises(InventoryValidationError):
        parse_inventory_snapshot({**new.to_mapping(), "contract_version": "inventory/2.0"})
    with pytest.raises(InventoryValidationError):
        parse_inventory_snapshot({"snapshot_id": "x"})


def test_a_1_0_reader_rejects_1_1_and_vice_versa():
    with pytest.raises(InventoryValidationError):
        InventorySnapshot.from_mapping(snap11().to_mapping())
    with pytest.raises(InventoryValidationError):
        InventorySnapshotV11.from_mapping(_snap10().to_mapping())


def test_upgrade_requires_a_stated_origin_and_keeps_completeness():
    old = _snap10()
    up = upgrade_to_1_1(old, evidence_origin="lab_restored_backup")
    assert up.contract_version == "inventory/1.1" and up.complete and up.snapshot_id == old.snapshot_id
    assert up.coverage == {"local": "complete", "site": "not_assessed"} and up.scope == "local_server"
    with pytest.raises(InventoryValidationError):
        upgrade_to_1_1(old, evidence_origin="unknown")
    bad = InventorySnapshot.build(snapshot_id="s-2", source_code="src", connector_id="vendor.conn", connector_version="1.2.3",
                                  generated_at=NOW, complete=False, blocking_issues=(HIST,))
    up2 = upgrade_to_1_1(bad, evidence_origin="live_customer_site")
    assert not up2.complete and up2.coverage["local"] == "incomplete" and up2.blocking_issues == (HIST,)
    with pytest.raises(InventoryValidationError):
        upgrade_to_1_1(snap11(), evidence_origin="lab_restored_backup")   # only 1.0 can be upgraded


# ---------------------------------------------------------------- EBO producer
def _report(**kw):
    r = DiscoveryReport()
    r.error_codes.update(kw.get("codes", {}))
    r.incomplete_reasons.update(kw.get("reasons", {}))
    r.error_relations.update(kw.get("relations", {}))
    return r


def test_ebo_producer_adds_the_category_and_removes_nothing():
    report = _report(codes={"TIMEOUT": 68, "INVALID_REFERENCE": 24},
                     reasons={"unrelated_error": 92}, relations={"00:unrelated": 92})
    s = inv.build_snapshot_v11((), (), report, discovery_complete=False, evidence_origin="lab_restored_backup",
                               subordinate_server_timeouts=68, snapshot_id="s", generated_at=NOW)
    got = {(i.kind, i.code): i.count for i in s.blocking_issues}
    assert got[("unavailable_reference", "subordinate_server_unavailable")] == 68
    assert got[("error_code", "TIMEOUT")] == 68 and got[("error_code", "INVALID_REFERENCE")] == 24    # preserved, separate
    assert got[("incomplete_reason", "unrelated_error")] == 92
    assert not s.complete and s.scope == "local_server"
    assert s.coverage == {"local": "incomplete", "site": "incomplete"}
    assert s.evidence_origin == "lab_restored_backup"


def test_ebo_producer_never_derives_the_count_and_never_exceeds_the_timeouts_seen():
    report = _report(codes={"TIMEOUT": 5}, reasons={"container_timeout": 5})
    plain = inv.build_snapshot_v11((), (), report, discovery_complete=False, evidence_origin="live_customer_site")
    assert ("unavailable_reference", "subordinate_server_unavailable") not in {(i.kind, i.code) for i in plain.blocking_issues}
    assert plain.coverage == {"local": "incomplete", "site": "not_assessed"}
    with pytest.raises(ValueError):
        inv.build_snapshot_v11((), (), report, discovery_complete=False, evidence_origin="live_customer_site",
                               subordinate_server_timeouts=6)
    with pytest.raises(ValueError):
        inv.build_snapshot_v11((), (), report, discovery_complete=False, evidence_origin="live_customer_site",
                               subordinate_server_timeouts=True)


def test_ebo_producer_complete_walk_is_local_complete_and_site_not_assessed():
    s = inv.build_snapshot_v11((ExternalAsset("A1", "device", "AHU"),), (), _report(), discovery_complete=True,
                               evidence_origin="live_customer_site", evidence_digest=DIGEST)
    assert s.complete and s.coverage == {"local": "complete", "site": "not_assessed"} and s.evidence_digest == DIGEST
