"""Task 4: register_default_tools and the production CoverageProvider (no database)."""
from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pytest

from app.boxes.analytics.impl.tools import maintenance_candidates as mc
from app.boxes.analytics.impl.tools.coverage import SourceCoverage, assess_coverage
from app.boxes.analytics.impl.tools import default_tools
from app.boxes.analytics.impl.tools.default_tools import (DEFAULT_TOOL_NAMES, ensure_default_tools_registered,
                                            register_default_tools)
from app.boxes.analytics.impl.tools.maintenance_candidates import assess_maintenance_coverage
from app.boxes.analytics.impl.tools.production_coverage import (COVERAGE_FILE_ENV, AttestedCoverageProvider, CoverageAttestation,
                                                   CoverageConfigError, StaticCoverageStore, coverage_provider_from_environment,
                                                   load_attestations)
from app.boxes.analytics.impl.tools.registry import DEFAULT_REGISTRY, ToolRegistry, ToolRegistryError

NOW = datetime(2026, 11, 30, 12, tzinfo=timezone.utc)
START, END = datetime(2026, 11, 1, tzinfo=timezone.utc), datetime(2026, 11, 3, tzinfo=timezone.utc)


def attestation(**overrides) -> CoverageAttestation:
    base = dict(building_code="MAIN-TOWER", source_code="SRC-A", supports_history_events=True,
                supports_history_telemetry=True, retrieval_confirmed_complete=True,
                covered_from=datetime(2026, 10, 1, tzinfo=timezone.utc), covered_to=datetime(2026, 11, 20, tzinfo=timezone.utc),
                data_as_of=datetime(2026, 11, 19, 23, tzinfo=timezone.utc), attested_by="Ahmed",
                attested_at=datetime(2026, 11, 21, tzinfo=timezone.utc), reference="SYNC-RUN-42")
    return CoverageAttestation(**{**base, **overrides})


def provider(*items, clock=lambda: NOW):
    return AttestedCoverageProvider(StaticCoverageStore(items), clock=clock)


# ------------------------------------------------------------------------------------------- registration
@contextmanager
def no_db():
    raise AssertionError("registering must not open a database connection")
    yield


def test_register_default_tools_registers_exactly_the_three_tools_once():
    registry = ToolRegistry()
    specs = register_default_tools(registry, cursor_factory=no_db, coverage_provider=provider())
    assert tuple(s.name for s in specs) == DEFAULT_TOOL_NAMES == ("doors.after_hours", "devices.offline_frequency",
                                                                  "maintenance.candidates")
    assert registry.names() == sorted(DEFAULT_TOOL_NAMES) and len(registry) == 3
    assert {t["name"] for t in registry.agent_tools()} == {"doors__after_hours", "devices__offline_frequency",
                                                            "maintenance__candidates"}


def test_second_registration_fails_without_leaving_a_half_populated_registry():
    registry = ToolRegistry()
    register_default_tools(registry, cursor_factory=no_db, coverage_provider=provider())
    with pytest.raises(ToolRegistryError):
        register_default_tools(registry, cursor_factory=no_db, coverage_provider=provider())
    partial = ToolRegistry([next(iter(register_default_tools(ToolRegistry(), cursor_factory=no_db, coverage_provider=provider())))])
    with pytest.raises(ToolRegistryError):
        register_default_tools(partial, cursor_factory=no_db, coverage_provider=provider())
    assert len(partial) == 1                                   # nothing was added by the failed call


def test_ensure_default_tools_registered_is_idempotent(monkeypatch):
    monkeypatch.setattr(default_tools, "coverage_provider_from_environment", lambda clock=None: provider())
    monkeypatch.setattr("app.boxes.analytics.impl.readonly.default_readonly_cursor_factory", lambda: no_db)
    registry = ToolRegistry()
    first = ensure_default_tools_registered(registry)
    second = ensure_default_tools_registered(registry)
    assert tuple(spec.name for spec in first) == DEFAULT_TOOL_NAMES
    assert second == first
    assert tuple(registry.names()) == tuple(sorted(DEFAULT_TOOL_NAMES))
    assert len(registry) == 3


def test_importing_the_wiring_registers_nothing_in_the_default_registry():
    assert len(DEFAULT_REGISTRY) == 0


def test_registered_tool_parameters_never_expose_trusted_wiring():
    registry = ToolRegistry()
    register_default_tools(registry, cursor_factory=no_db, coverage_provider=provider())
    for tool in registry.agent_tools():
        props = set(tool["parameters"]["properties"])
        assert not props & {"coverage_provider", "scoring_policy", "confirmed_timezone_buildings", "max_rows",
                            "approval", "approved", "cursor", "auth_context"}


def test_default_maintenance_wiring_is_locked_until_a_policy_is_approved():
    registry = ToolRegistry()
    register_default_tools(registry, cursor_factory=no_db, coverage_provider=provider())
    handler = registry.get("maintenance.candidates").handler
    assert handler.__closure__ is not None
    closed_over = [cell.cell_contents for cell in handler.__closure__]
    policies = [c for c in closed_over if isinstance(c, mc.ScoringPolicy)]
    assert policies and not policies[0].approved


def test_default_coverage_provider_comes_from_the_environment(monkeypatch, tmp_path):
    monkeypatch.delenv(COVERAGE_FILE_ENV, raising=False)
    empty = coverage_provider_from_environment()
    assert empty("MAIN-TOWER", START, END, ["SRC-A"]) == {}


# ------------------------------------------------------------------------------------------- the provider
def test_covered_window_is_confirmed_for_all_three_tools_through_one_provider():
    p = provider(attestation())
    reports = p("MAIN-TOWER", START, END, ("SRC-A",))
    assert set(reports) == {"SRC-A"} and isinstance(reports["SRC-A"], SourceCoverage)
    shared = assess_coverage(p, "MAIN-TOWER", ["SRC-A"], START, END)               # doors / devices contract
    assert shared.confirmed_complete and shared.data_as_of == datetime(2026, 11, 19, 23, tzinfo=timezone.utc)
    maint = assess_maintenance_coverage(p, "MAIN-TOWER", ["SRC-A"], START, END)    # maintenance contract
    assert maint.complete


def test_nothing_is_confirmed_without_an_attestation():
    p = provider()
    assert p("MAIN-TOWER", START, END, ("SRC-A",)) == {}
    assert not assess_coverage(p, "MAIN-TOWER", ["SRC-A"], START, END).confirmed_complete
    assert not assess_maintenance_coverage(p, "MAIN-TOWER", ["SRC-A"], START, END).complete


def test_attestation_does_not_cover_a_window_it_does_not_span():
    p = provider(attestation(covered_to=datetime(2026, 11, 2, tzinfo=timezone.utc), data_as_of=None))
    assert not assess_coverage(p, "MAIN-TOWER", ["SRC-A"], START, END).confirmed_complete
    assert not assess_maintenance_coverage(p, "MAIN-TOWER", ["SRC-A"], START, END).complete


def test_telemetry_and_event_history_and_completeness_are_each_required_by_maintenance():
    for field in ("supports_history_telemetry", "supports_history_events", "retrieval_confirmed_complete"):
        p = provider(attestation(**{field: False}))
        assert not assess_maintenance_coverage(p, "MAIN-TOWER", ["SRC-A"], START, END).complete, field
    # events-only history is still enough for the two event tools
    events_only = provider(attestation(supports_history_telemetry=False))
    assert assess_coverage(events_only, "MAIN-TOWER", ["SRC-A"], START, END).confirmed_complete


def test_an_attestation_is_scoped_to_its_own_building_and_source():
    p = provider(attestation())
    assert p("DATA-CENTER-ANNEX", START, END, ("SRC-A",)) == {}
    assert p("MAIN-TOWER", START, END, ("SRC-B",)) == {}
    assert set(p("MAIN-TOWER", START, END, ("SRC-A", "SRC-B"))) == {"SRC-A"}
    assert p("MAIN-TOWER", START, END, ()) == {}


def test_future_dated_attestations_are_not_trusted():
    future_to = attestation(covered_to=NOW + timedelta(days=2))
    assert provider(future_to)("MAIN-TOWER", START, END, ("SRC-A",)) == {}
    future_at = attestation(attested_at=NOW + timedelta(days=2))
    assert provider(future_at)("MAIN-TOWER", START, END, ("SRC-A",)) == {}
    within_skew = attestation(covered_to=NOW + timedelta(minutes=1), data_as_of=None)
    assert set(provider(within_skew)("MAIN-TOWER", START, END, ("SRC-A",))) == {"SRC-A"}


def test_unknown_data_as_of_stays_unknown():
    report = provider(attestation(data_as_of=None))("MAIN-TOWER", START, END, ("SRC-A",))["SRC-A"]
    assert report.data_as_of is None


@pytest.mark.parametrize("overrides", [
    {"attested_by": " "}, {"reference": ""}, {"building_code": ""}, {"supports_history_events": "yes"},
    {"covered_from": datetime(2026, 10, 1)}, {"covered_to": datetime(2026, 9, 1, tzinfo=timezone.utc)},
    {"data_as_of": datetime(2026, 12, 31, tzinfo=timezone.utc)}, {"attested_at": datetime(2026, 11, 21)},
])
def test_malformed_attestations_are_rejected_at_construction(overrides):
    with pytest.raises(CoverageConfigError):
        attestation(**overrides)


def test_duplicate_attestations_for_one_source_are_ambiguous():
    with pytest.raises(CoverageConfigError):
        StaticCoverageStore([attestation(), attestation(reference="OTHER")])


# ------------------------------------------------------------------------------------------- the file
def entry(**overrides):
    base = {"building_code": "MAIN-TOWER", "source_code": "SRC-A", "supports_history_events": True,
            "supports_history_telemetry": True, "retrieval_confirmed_complete": True,
            "covered_from": "2026-10-01T00:00:00Z", "covered_to": "2026-11-20T00:00:00Z",
            "data_as_of": "2026-11-19T23:00:00Z", "attested_by": "Ahmed", "attested_at": "2026-11-21T00:00:00Z",
            "reference": "SYNC-RUN-42"}
    return {**base, **overrides}


def write(tmp_path, document):
    path = tmp_path / "coverage.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def test_environment_provider_loads_the_attestation_file(tmp_path):
    path = write(tmp_path, {"attestations": [entry(), entry(source_code="SRC-B", data_as_of=None)]})
    p = coverage_provider_from_environment({COVERAGE_FILE_ENV: str(path)}, clock=lambda: NOW)
    assert set(p("MAIN-TOWER", START, END, ("SRC-A", "SRC-B"))) == {"SRC-A", "SRC-B"}
    assert assess_maintenance_coverage(p, "MAIN-TOWER", ["SRC-A", "SRC-B"], START, END).complete


@pytest.mark.parametrize("document", [
    [], {"attestations": {}}, {"attestations": [], "extra": 1}, {"attestations": [entry(unknown_field=1)]},
    {"attestations": [{k: v for k, v in entry().items() if k != "reference"}]},
    {"attestations": [entry(covered_to="2026-11-20T00:00:00")]},            # no offset
    {"attestations": [entry(covered_from="yesterday")]},
    {"attestations": [entry(retrieval_confirmed_complete="true")]},
    {"attestations": [entry(), entry()]},
])
def test_a_set_but_malformed_file_is_an_error_not_a_silent_downgrade(tmp_path, document):
    with pytest.raises(CoverageConfigError):
        coverage_provider_from_environment({COVERAGE_FILE_ENV: str(write(tmp_path, document))})


def test_missing_or_unreadable_file_is_an_error(tmp_path):
    with pytest.raises(CoverageConfigError):
        load_attestations(tmp_path / "does-not-exist.json")
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(CoverageConfigError):
        load_attestations(bad)
