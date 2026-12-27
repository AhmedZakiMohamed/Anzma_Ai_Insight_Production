"""Canonical metric catalogue v2: invariants, conversions, Site Mapping rejections, and parity with migration 031 (its text).

Pure unit tests: no database, no network, no BMS. The same parity against a real PostgreSQL is
tests/integration/test_metric_catalogue_migration.py.
"""
from __future__ import annotations

import ast
import copy
import re
from pathlib import Path

import pytest

from connectors.engine import units as u
from connectors.ebo_ews.mapping import MappingError, parse_mapping
from tests.fixtures.ebo_ews.synthetic import ASSETS, approve, mapping_doc

ROOT = Path(__file__).resolve().parents[2]
MIGRATION = (ROOT / "db/migrations/031_metric_catalogue_v2.sql").read_text(encoding="utf-8")
NEW = ("energy_kwh", "chilled_water_flow", "differential_pressure", "valve_position", "co2_concentration")
ORIGINAL = {"temperature": "C", "humidity": "%", "power_kw": "kW", "cpu_load": "%", "packet_loss": "%",
            "bandwidth_util": "%", "smoke_level": "%/m", "camera_fps": "fps"}


# ---------------------------------------------------------------- the catalogue itself
def test_original_eight_metrics_and_units_are_unchanged():
    assert {k: v for k, v in u.METRIC_UNITS.items() if k in ORIGINAL} == ORIGINAL
    assert set(u.METRIC_UNITS) == set(ORIGINAL) | set(NEW)
    for code in ORIGINAL:
        d = u.METRIC_CATALOGUE[code]
        assert (d.kind, d.aggregation, d.min_plausible, d.max_plausible, d.since) == (u.INSTANTANEOUS, u.MEAN, None, None, 1)


@pytest.mark.parametrize("code,unit,dimension,kind,aggregation", [
    ("energy_kwh", "kWh", "energy", u.CUMULATIVE, u.DELTA),
    ("chilled_water_flow", "m3/h", "volumetric_flow", u.INSTANTANEOUS, u.MEAN),
    ("differential_pressure", "kPa", "pressure", u.INSTANTANEOUS, u.MEAN),
    ("valve_position", "%", "ratio", u.INSTANTANEOUS, u.MEAN),
    ("co2_concentration", "ppm", "volume_fraction", u.INSTANTANEOUS, u.MEAN),
])
def test_each_new_metric_definition(code, unit, dimension, kind, aggregation):
    d = u.METRIC_CATALOGUE[code]
    assert (d.unit, d.dimension, d.kind, d.aggregation, d.systems, d.since) == (unit, dimension, kind, aggregation, ("HVAC",), 2)
    assert d.description and u.UNIT_DIMENSIONS[unit] == dimension


def test_catalogue_is_self_consistent_and_validation_runs():
    u.validate_catalogue()
    assert len({m.code for m in u.METRICS}) == len(u.METRICS)


def test_kw_and_kwh_are_different_dimensions_and_kinds():
    kw, kwh = u.METRIC_CATALOGUE["power_kw"], u.METRIC_CATALOGUE["energy_kwh"]
    assert (kw.dimension, kw.kind, kw.aggregation) == ("power", u.INSTANTANEOUS, u.MEAN)
    assert (kwh.dimension, kwh.kind, kwh.aggregation) == ("energy", u.CUMULATIVE, u.DELTA)
    assert u.accepted_source_units("power_kw") == ("kW", "W")
    assert u.accepted_source_units("energy_kwh") == ("kWh", "Wh", "MWh")
    assert not set(u.accepted_source_units("power_kw")) & set(u.accepted_source_units("energy_kwh"))


def test_flow_rate_pressure_and_ratio_do_not_share_units():
    assert set(u.accepted_source_units("chilled_water_flow")) == {"m3/h", "L/s", "L/min", "L/h", "gpm_us"}
    assert set(u.accepted_source_units("differential_pressure")) == {"kPa", "Pa", "bar", "psi"}
    assert u.accepted_source_units("co2_concentration") == ("ppm",)
    assert "m3" not in u.UNIT_DIMENSIONS and "kPa" not in u.accepted_source_units("chilled_water_flow")


def test_cumulative_metrics_must_declare_a_nonnegative_lower_bound(monkeypatch):
    broken = u.MetricDef("x_counter", "d", "energy", "kWh", kind=u.CUMULATIVE, systems=("HVAC",))
    monkeypatch.setattr(u, "METRICS", u.METRICS + (broken,))
    with pytest.raises(RuntimeError, match="non-negative lower bound"):
        u.validate_catalogue()


def test_a_conversion_across_dimensions_is_refused_at_load(monkeypatch):
    monkeypatch.setattr(u, "CONVERSIONS", {**u.CONVERSIONS, "bad": ("kWh", "kW", lambda v: v)})
    with pytest.raises(RuntimeError, match="different dimensions"):
        u.validate_catalogue()


def test_every_conversion_joins_one_dimension():
    for name, (src, target, _fn) in u.CONVERSIONS.items():
        assert u.UNIT_DIMENSIONS[src] == u.UNIT_DIMENSIONS[target], name


# ---------------------------------------------------------------- deterministic conversions
@pytest.mark.parametrize("name,value,expected", [
    ("Wh_to_kWh", 2500.0, 2.5), ("MWh_to_kWh", 1.5, 1500.0), ("identity_kWh", 7.0, 7.0),
    ("Ls_to_m3h", 10.0, 36.0), ("Lmin_to_m3h", 100.0, 6.0), ("Lh_to_m3h", 5000.0, 5.0), ("identity_m3h", 12.0, 12.0),
    ("gpm_us_to_m3h", 100.0, 22.712470704),
    ("Pa_to_kPa", 1500.0, 1.5), ("bar_to_kPa", 2.0, 200.0), ("psi_to_kPa", 10.0, 68.94757293168), ("identity_kPa", 3.0, 3.0),
    ("identity_ppm", 650.0, 650.0),
    ("degF_to_C", 212.0, 100.0), ("K_to_C", 273.15, 0.0), ("W_to_kW", 1500.0, 1.5),
])
def test_accepted_conversions_are_exact_and_deterministic(name, value, expected):
    fn = u.CONVERSIONS[name][2]
    assert fn(value) == pytest.approx(expected, rel=1e-9)
    assert fn(value) == fn(value)


# ---------------------------------------------------------------- Site Mapping validation
def _point(metric, source_unit, conversion, n=7):
    return {"point_external_id": f"01/Synth/Plant/Asset{n}/Extra", "asset_external_id": ASSETS[n - 1], "metric_code": metric,
            "source_unit": source_unit, "conversion": conversion, "quality_rules": {"ok": "GOOD"}}


def _with(*points):
    doc = mapping_doc()
    doc["points"] = list(doc["points"]) + list(points)
    return doc


@pytest.mark.parametrize("metric,src,conv", [
    ("energy_kwh", "Wh", "Wh_to_kWh"), ("energy_kwh", "MWh", "MWh_to_kWh"), ("energy_kwh", "kWh", "identity_kWh"),
    ("chilled_water_flow", "L/s", "Ls_to_m3h"), ("chilled_water_flow", "gpm_us", "gpm_us_to_m3h"),
    ("differential_pressure", "psi", "psi_to_kPa"), ("differential_pressure", "Pa", "Pa_to_kPa"),
    ("valve_position", "%", "identity_percent"), ("co2_concentration", "ppm", "identity_ppm"),
])
def test_new_metrics_accept_their_declared_conversions(metric, src, conv):
    pm = parse_mapping(_with(_point(metric, src, conv))).point("01/Synth/Plant/Asset7/Extra")
    assert (pm.metric_code, pm.unit) == (metric, u.METRIC_UNITS[metric])


@pytest.mark.parametrize("metric,src,conv,fragment", [
    ("power_kw", "Wh", "Wh_to_kWh", "canonical unit"),                 # an energy conversion on a power metric
    ("energy_kwh", "W", "W_to_kW", "canonical unit"),                  # a power conversion on an energy metric (kW != kWh)
    ("energy_kwh", "kW", "identity_kW", "canonical unit"),
    ("chilled_water_flow", "kPa", "identity_kPa", "canonical unit"),   # pressure on a flow metric
    ("differential_pressure", "m3/h", "identity_m3h", "canonical unit"),
    ("temperature", "Pa", "Pa_to_kPa", "canonical unit"),
    ("co2_concentration", "%", "identity_percent", "canonical unit"),  # percent is not ppm: no implicit scaling
    ("valve_position", "ppm", "identity_ppm", "canonical unit"),
    ("temperature", "C", "no_such_conversion", "closed conversion table"),
    ("no_such_metric", "C", "identity_C", "known Core metric"),
    ("supply_air_temp", "C", "identity_C", "known Core metric"),
    ("energy_kwh", "MWh", "Wh_to_kWh", "source_unit does not match"),  # right target, wrong declared source unit
])
def test_incompatible_or_unsupported_mappings_are_refused_with_an_actionable_message(metric, src, conv, fragment):
    with pytest.raises(MappingError, match=fragment) as err:
        parse_mapping(_with(_point(metric, src, conv)))
    text = str(err.value)
    assert "points[3]" in text                                           # says which entry
    if fragment == "canonical unit":
        assert "use one of:" in text                                     # and what would be valid
    if fragment == "known Core metric":
        assert "energy_kwh" in text                                      # and lists the metrics that are


@pytest.mark.parametrize("bad_metric", [None, 5, ["temperature"], "", "Temperature", " temperature", "temperature "])
def test_there_is_no_free_text_metric(bad_metric):
    with pytest.raises(MappingError):
        parse_mapping(_with(_point(bad_metric, "C", "identity_C")))


def test_one_asset_and_metric_pair_still_maps_once():
    doc = _with(_point("energy_kwh", "Wh", "Wh_to_kWh"), _point("energy_kwh", "kWh", "identity_kWh"))
    doc["points"][-1]["point_external_id"] = "01/Synth/Plant/Asset7/Other"
    with pytest.raises(MappingError, match="another point already maps"):
        parse_mapping(doc)


def test_existing_mapping_digest_is_unaffected_by_the_catalogue():
    base = mapping_doc()
    assert parse_mapping(base).point("01/Synth/Plant/Asset1/Temp").convert(212.0) == pytest.approx(100.0)
    before = copy.deepcopy(base)
    parse_mapping(approve(base))
    assert base == before


# ---------------------------------------------------------------- parity with migration 031 (text)
def _migration_rows():
    block = MIGRATION.split("INSERT INTO _metric_catalogue_v2 VALUES", 1)[1].split(";\n", 1)[0]
    rows = []
    for line in block.strip().splitlines():
        line = line.strip().rstrip(",").rstrip(";")
        rows.append(ast.literal_eval(line.replace("NULL", "None")))
    return rows


def test_migration_rows_equal_the_code_catalogue():
    rows = {r[0]: r for r in _migration_rows()}
    assert set(rows) == set(u.METRIC_CATALOGUE)
    for code, d in u.METRIC_CATALOGUE.items():
        name, unit, description, dimension, kind, aggregation, lo, hi = rows[code]
        assert (unit, description, dimension, kind, aggregation, lo, hi) == \
               (d.unit, d.description, d.dimension, d.kind, d.aggregation, d.min_plausible, d.max_plausible), code


def test_migration_compat_rows_cover_exactly_the_new_metrics():
    block = MIGRATION.split("FROM (VALUES", 1)[1].split(") AS v(name, system_code)", 1)[0]
    pairs = set(re.findall(r"\('(\w+)', '(\w+)'\)", block))
    assert pairs == {(m.code, s) for m in u.METRICS if m.since >= 2 for s in m.systems}


def test_migration_is_one_idempotent_additive_transaction():
    sql = "\n".join(line for line in MIGRATION.splitlines() if not line.lstrip().startswith("--"))
    assert sql.lstrip().startswith("BEGIN;") and sql.rstrip().endswith("COMMIT;")
    assert "INSERT INTO schema_migrations(version) VALUES ('031_metric_catalogue_v2')" in sql and "ON CONFLICT (version) DO NOTHING" in sql
    assert not re.search(r"(?i)\b(DROP\s+(TABLE|COLUMN)|TRUNCATE|DELETE\s+FROM)\b", sql)      # nothing destructive outside the rollback comment
    assert not re.search(r"(?i)UPDATE\s+telemetry_records|INSERT\s+INTO\s+telemetry_records", sql)
    assert "ADD COLUMN IF NOT EXISTS" in sql and "ON CONFLICT (name) DO NOTHING" in sql
