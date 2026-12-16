"""Site mapping: exact ids, closed conversions, digest-pinned approval, lab/live separation. Synthetic data; no EBO contact."""
from __future__ import annotations

import copy
import json

import pytest

from connectors.ebo_ews import mapping as m
from tests.fixtures.ebo_ews.synthetic import ASSETS, approve, mapping_doc, snapshot


def bad(mutator, match):
    doc = mapping_doc()
    mutator(doc)
    with pytest.raises(m.MappingError, match=match):
        m.parse_mapping(doc)


def test_example_parses_and_matches_exact_ids_only():
    mp = m.parse_mapping(mapping_doc())
    assert mp.point("01/Synth/Plant/Asset1/Temp").metric_code == "temperature"
    for near in ("01/Synth/Plant/Asset1/temp", "01/Synth/Plant/Asset1/Temp ", "01/Synth/Plant/Asset1/*", "01/Synth/Plant/Asset1", "Temp"):
        assert mp.point(near) is None          # never case-folded, trimmed, globbed or matched by name or prefix
    assert mp.alarm_source("05/Synth/Plant/Asset1/Alarm") and mp.alarm_source("05/Synth/Plant/Asset1/alarm") is None


def test_conversions_use_the_closed_table():
    pm = m.parse_mapping(mapping_doc()).point("01/Synth/Plant/Asset1/Temp")
    assert pm.convert(212.0) == pytest.approx(100.0) and pm.unit == "C"
    assert m.parse_mapping(mapping_doc()).point("01/Synth/Plant/Asset4/Power").convert(1500.0) == 1.5


@pytest.mark.parametrize("mutator,match", [
    (lambda d: d["points"][0].update(conversion="degC_to_F"), "closed conversion table"),
    (lambda d: d["points"][0].update(source_unit="K"), "source_unit"),
    (lambda d: d["points"][0].update(conversion="W_to_kW", source_unit="W"), "canonical unit"),   # kW target on a temperature metric
    (lambda d: d["points"][0].update(metric_code="supply_air_temp"), "known Core metric"),
    (lambda d: d["points"][0].update(quality_rules={"ok": "FINE"}), "not one of"),
    (lambda d: d["points"][0].update(quality_rules={}), "non-empty"),
    (lambda d: d["points"].append(dict(d["points"][0])), "duplicate point_external_id"),
    (lambda d: d["points"].append({**d["points"][0], "point_external_id": "01/Synth/Plant/Asset1/Temp2"}), "asset and metric"),
    (lambda d: d["points"][0].update(point_external_id=" 01/x"), "exact id"),
    (lambda d: d["points"][0].update(unexpected=1), "fields must be exactly"),
    (lambda d: d.update(extra=1), "mapping fields mismatch"),
    (lambda d: d.update(origin="lab"), "origin must be"),
    (lambda d: d.update(source_code="bad code!"), "source_code is malformed"),
    (lambda d: d.update(inventory_snapshot_ref="abc"), "inventory_snapshot_ref"),
    (lambda d: d["alarm_sources"][0]["transition_map"].update(raised="link_down"), "not supported for EBO"),
    (lambda d: d["alarm_sources"][0]["transition_map"].update(raised="offline_start"), "not supported for EBO"),
    (lambda d: d["alarm_sources"][0]["transition_map"].update(raised="camera_offline"), "not supported for EBO"),
    (lambda d: d["alarm_sources"][0]["severity_map"].update(high="FATAL"), "not one of"),
])
def test_malformed_mappings_are_refused(mutator, match):
    bad(mutator, match)


def test_approval_is_bound_to_the_exact_content_and_the_one_approver():
    doc = approve(mapping_doc())
    assert m.parse_mapping(doc).approved
    m.parse_mapping(doc).require_approved()
    # any change to the content voids the approval, including a unit, a quality token, an id or the origin
    for mutate in (lambda d: d["points"][0]["quality_rules"].update(extra="GOOD"),
                   lambda d: d["points"][0].update(point_external_id="01/Synth/Plant/Asset1/Temp2"),
                   lambda d: d["alarm_sources"][0]["severity_map"].update(low="INFO"),
                   lambda d: d.update(building_code="OTHER")):
        changed = copy.deepcopy(doc)
        mutate(changed)
        mp = m.parse_mapping(changed)
        assert not mp.approved
        with pytest.raises(m.MappingNotApproved):
            mp.require_approved()
    # approval from anybody else, or a draft, is not an approval
    for review in ({**doc["review"], "approved_by": "Someone Else"}, {"status": "draft"}):
        other = {**doc, "review": review}
        assert not m.parse_mapping(other).approved


def test_review_block_does_not_change_the_digest_but_content_does():
    base = mapping_doc()
    assert m.compute_digest(base) == m.compute_digest(approve(base))
    changed = copy.deepcopy(base)
    changed["points"][0]["metric_code"] = "humidity"
    changed["points"][0]["conversion"], changed["points"][0]["source_unit"] = "identity_percent", "%"
    assert m.compute_digest(changed) != m.compute_digest(base)


def test_lab_and_live_never_cross():
    lab = m.parse_mapping(approve(mapping_doc()))
    lab.require_origin("lab_restored_backup", "EBO-SYNTH-LAB")
    for origin, source in (("live_customer_site", "EBO-SYNTH-LAB"), ("lab_restored_backup", "EBO-LIVE")):
        with pytest.raises(m.MappingError, match="never cross"):
            lab.require_origin(origin, source)
    # changing the origin is a content change: the previous approval no longer holds
    flipped = approve(mapping_doc())
    flipped["origin"] = "live_customer_site"
    assert not m.parse_mapping(flipped).approved


def test_inventory_cross_check_passes_and_reports_each_problem_kind():
    snap = snapshot()
    ok = m.parse_mapping(mapping_doc(snap))
    assert m.check_against_inventory(ok, snap) == []
    problems = lambda doc, s=snap: m.check_against_inventory(m.parse_mapping(doc), s)  # noqa: E731
    d = mapping_doc(snap); d["points"][0]["point_external_id"] = "01/Synth/Plant/Asset1/Missing"
    assert any("not in the inventory" in p for p in problems(d))
    d = mapping_doc(snap); d["points"][0].update(point_external_id="01/Synth/Plant/Asset3/Running")   # boolean point: not telemetry
    assert any("not numeric" in p for p in problems(d))
    d = mapping_doc(snap); d["points"][0]["asset_external_id"] = ASSETS[1]
    assert any("different inventory asset" in p for p in problems(d))
    d = mapping_doc(snap); d["points"][0].update(source_unit="K", conversion="K_to_C")                 # inventory says degF
    assert any("differs from the declared source_unit" in p for p in problems(d))
    d = mapping_doc(snap); d["inventory_snapshot_ref"] = "sha256:" + "0" * 64
    assert any("content_hash" in p for p in problems(d))
    assert any("evidence_origin differs" in p for p in problems(mapping_doc(origin="live_customer_site"), snap))
    d = mapping_doc(snap); d["source_code"] = "EBO-OTHER"
    assert any("source_code differs" in p for p in problems(d))


def test_gaps_are_counts_with_detail_kept_separately():
    snap = snapshot()
    counts, detail = m.mapping_gaps(m.parse_mapping(mapping_doc(snap)), snap)
    assert counts.assets_total == 7 and counts.assets_without_mapped_points == 5
    assert counts.numeric_points_total == 6 and counts.numeric_points_unmapped == 4      # float/integer points only
    assert counts.mapped_points_missing_from_inventory == 0 and counts.mapped_points_not_numeric == 0
    assert "01/Synth/Plant/Asset3/Running" not in detail["numeric_points_unmapped"]      # boolean is not a telemetry candidate
    assert set(counts.to_mapping()) and all(isinstance(v, int) for v in counts.to_mapping().values())


def test_load_mapping_reads_files_and_refuses_non_finite_numbers(tmp_path):
    path = tmp_path / "map.json"
    path.write_text(json.dumps(mapping_doc()))
    assert m.load_mapping(path).source_code == "EBO-SYNTH-LAB"
    path.write_text('{"format": NaN}')
    with pytest.raises(m.MappingError):
        m.load_mapping(path)
    with pytest.raises(m.MappingError):
        m.load_mapping(tmp_path / "missing.json")


def test_committed_example_is_a_valid_unapproved_draft():
    from pathlib import Path
    doc = json.loads((Path(__file__).resolve().parents[2] / "docs/plans/specs/ebo-operational/mappings.example.json").read_text())
    mp = m.parse_mapping(doc)
    assert not mp.approved and mp.review["status"] == "draft"
