"""Task 4: run_tool guards, with fake tools and no database (the SQL-backed proof is tests/integration/test_tool_runner_sql.py)."""
from __future__ import annotations

import logging
from contextlib import contextmanager
from datetime import datetime, timezone

import pytest

from app.boxes.analytics.impl.tools.envelope import (Envelope, EnvelopeBuilder, EvidenceRef, Limitation, LimitationCode, ResultStatus,
                                       Row)
from app.boxes.analytics.impl.tools.registry import ToolRegistry
from app.boxes.analytics.impl.tools.spec import ToolSpec
from app.boxes.analytics.impl import tool_runner as tr
from app.boxes.analytics.impl.tool_runner import AuthContext, run_tool

NOW = datetime(2026, 11, 30, tzinfo=timezone.utc)
SCHEMA = {"type": "object", "properties": {"building": {"type": "string"}, "start": {"type": "string"},
                                           "end": {"type": "string"}}, "required": ["building", "start", "end"]}
GOOD = {"building": "MAIN-TOWER", "start": "2026-11-01", "end": "2026-11-02"}
COLUMNS = ("building_code", "asset_code")


class FakeTool:
    """A tool whose handler records calls and returns a configurable envelope."""
    def __init__(self, rows_with_evidence=True, status=ResultStatus.COMPLETE, building_echo=None, raises=None):
        self.calls, self.rows_with_evidence, self.status = [], rows_with_evidence, status
        self.building_echo, self.raises = building_echo, raises

    def __call__(self, **arguments) -> Envelope:
        self.calls.append(arguments)
        if self.raises:
            raise self.raises
        refs = (EvidenceRef("event_record", "1", NOW, "door_forced"),) if self.rows_with_evidence else ()
        rows = (Row({"building_code": arguments["building"], "asset_code": "A-1"}, refs),)
        params = dict(arguments, building=self.building_echo or arguments["building"])
        limitations = () if self.status is ResultStatus.COMPLETE else (Limitation(LimitationCode.COMPLETION_NOT_CONFIRMED, "unconfirmed"),)
        return EnvelopeBuilder(tool="fake.tool", query_version="1", parameters=params, data_as_of=NOW, columns=COLUMNS,
                               rows=rows, status=self.status, limitations=limitations).build()


def registry_with(handler, name="fake.tool", schema=SCHEMA):
    return ToolRegistry([ToolSpec(name, "A fake tool.", schema, handler, "1")])


def ctx(*codes, subject="tester"):
    return AuthContext(subject, frozenset(codes))


def refused(env: Envelope, code: str):
    assert env.status is ResultStatus.CANNOT_COMPUTE and env.rows == () and env.total_rows == 0
    assert [lim.code for lim in env.limitations] == [code]
    assert env.limitations[0].message
    return env.limitations[0]


def run(handler_or_tool, args=None, auth=None, **kw):
    tool = handler_or_tool
    return run_tool("fake.tool", GOOD if args is None else args, ctx("MAIN-TOWER") if auth is None else auth,
                    registry=registry_with(tool), allow_unverified_evidence=True, **kw)


# ----------------------------------------------------------------------------- the happy path
def test_authorized_call_returns_the_tool_envelope_with_evidence():
    tool = FakeTool()
    env = run(tool)
    assert env.status is ResultStatus.COMPLETE and env.tool == "fake.tool" and len(tool.calls) == 1
    assert all(row.evidence_refs for row in env.rows)
    assert env.to_dict()["rows"][0]["evidence_refs"][0]["kind"] == "event_record"


def test_model_facing_underscore_name_is_accepted_and_none_args_mean_empty():
    tool = FakeTool()
    env = run_tool("fake__tool", GOOD, ctx("MAIN-TOWER"), registry=registry_with(tool), allow_unverified_evidence=True)
    assert env.status is ResultStatus.COMPLETE
    refused(run_tool("fake.tool", None, ctx("MAIN-TOWER"), registry=registry_with(tool), allow_unverified_evidence=True),
            "INVALID_PARAMETER")


# ----------------------------------------------------------------------------- unauthorized building
@pytest.mark.parametrize("auth", [ctx("OTHER-BUILDING"), ctx(), ctx("main-tower"), ctx("MAIN-TOWER ")])
def test_building_not_in_the_allow_list_is_refused_and_the_tool_never_runs(auth):
    tool = FakeTool()
    env = run(tool, auth=auth)
    lim = refused(env, "BUILDING_NOT_AUTHORIZED")
    assert tool.calls == []
    assert lim.details == {"reason": "BUILDING_NOT_AUTHORIZED"}
    assert "OTHER-BUILDING" not in str(env.to_dict())          # the allow-list itself is never echoed


def test_refusal_does_not_reveal_which_buildings_the_caller_may_read():
    env = run(FakeTool(), auth=ctx("SECRET-ANNEX"))
    assert "SECRET-ANNEX" not in str(env.to_dict())


@pytest.mark.parametrize("bad_context", [None, "MAIN-TOWER", {"authorized_buildings": ["MAIN-TOWER"]}, ["MAIN-TOWER"]])
def test_missing_or_untrusted_auth_context_authorizes_nothing(bad_context):
    tool = FakeTool()
    env = run_tool("fake.tool", GOOD, bad_context, registry=registry_with(tool), allow_unverified_evidence=True)
    lim = refused(env, "BUILDING_NOT_AUTHORIZED")
    assert lim.details["reason"] == "AUTH_CONTEXT_MISSING" and tool.calls == []


def test_whitespace_or_case_variants_of_the_building_do_not_slip_through():
    tool = FakeTool()
    for variant in ("main-tower", " MAIN-TOWER", "MAIN-TOWER\n"):
        refused(run(tool, args={**GOOD, "building": variant}), "BUILDING_NOT_AUTHORIZED")
    assert tool.calls == []


def test_authorizer_seam_is_pluggable_and_anything_but_true_denies():
    class Deny:
        def is_authorized(self, auth_context, building_code): return False
    class Truthy:
        def is_authorized(self, auth_context, building_code): return "yes"
    class Boom:
        def is_authorized(self, auth_context, building_code): raise RuntimeError("acl backend down")
    class Allow:
        def is_authorized(self, auth_context, building_code): return building_code == "ANY-ACL-BUILDING"
    for authorizer in (Deny(), Truthy(), Boom()):
        tool = FakeTool()
        refused(run(tool, authorizer=authorizer), "BUILDING_NOT_AUTHORIZED")
        assert tool.calls == []
    tool = FakeTool()
    env = run(tool, args={**GOOD, "building": "ANY-ACL-BUILDING"}, auth=ctx("irrelevant"), authorizer=Allow())
    assert env.status is ResultStatus.COMPLETE


def test_auth_context_validation():
    with pytest.raises(ValueError):
        AuthContext("x", "MAIN-TOWER")                    # a bare string would be split into characters
    with pytest.raises(ValueError):
        AuthContext("  ", frozenset({"A"}))
    with pytest.raises(ValueError):
        AuthContext("x", frozenset({""}))
    assert AuthContext("x", ["A", "A"]).authorized_buildings == frozenset({"A"})


# ----------------------------------------------------------------------------- missing data / bad request
def test_missing_required_arguments_come_back_as_a_structured_refusal():
    tool = FakeTool()
    env = run(tool, args={"building": "MAIN-TOWER"})
    lim = refused(env, "INVALID_PARAMETER")
    assert "start" in lim.message and tool.calls == []


@pytest.mark.parametrize("args", [{"start": "2026-11-01", "end": "2026-11-02"}, {**GOOD, "building": ""},
                                  {**GOOD, "building": 7}, {**GOOD, "building": None}])
def test_missing_or_malformed_building_is_invalid_not_authorized(args):
    tool = FakeTool()
    refused(run(tool, args=args), "INVALID_PARAMETER")
    assert tool.calls == []


def test_unknown_argument_and_unknown_tool_and_bad_shapes_are_refusals():
    tool = FakeTool()
    refused(run(tool, args={**GOOD, "scoring_policy": {"approved": True}}), "INVALID_PARAMETER")
    refused(run_tool("no.such_tool", GOOD, ctx("MAIN-TOWER"), registry=registry_with(tool), allow_unverified_evidence=True),
            "TOOL_UNAVAILABLE")
    refused(run_tool("fake.tool", ["building"], ctx("MAIN-TOWER"), registry=registry_with(tool), allow_unverified_evidence=True),
            "INVALID_PARAMETER")
    refused(run_tool(None, GOOD, ctx("MAIN-TOWER"), registry=registry_with(tool), allow_unverified_evidence=True),
            "INVALID_PARAMETER")
    assert tool.calls == []


def test_unserializable_arguments_do_not_break_the_envelope():
    class Weird: ...
    env = run(FakeTool(), args={**GOOD, "start": Weird()})
    assert env.status is ResultStatus.CANNOT_COMPUTE
    assert env.to_dict()["parameters"] == {"_omitted": "arguments are not JSON-representable"}
    cyc = {"building": "MAIN-TOWER"}
    cyc["self"] = cyc
    assert run(FakeTool(), args=cyc).status is ResultStatus.CANNOT_COMPUTE


def test_tool_that_is_not_building_scoped_is_refused():
    schema = {"type": "object", "properties": {"day": {"type": "string"}}, "required": ["day"]}
    tool = FakeTool()
    env = run_tool("fake.tool", {"day": "x", "building": "MAIN-TOWER"}, ctx("MAIN-TOWER"),
                   registry=registry_with(tool, schema=schema), allow_unverified_evidence=True)
    refused(env, "TOOL_UNAVAILABLE")
    assert tool.calls == []


def test_empty_registry_is_used_as_given_not_replaced_by_the_default():
    env = run_tool("fake.tool", GOOD, ctx("MAIN-TOWER"), registry=ToolRegistry(), allow_unverified_evidence=True)
    refused(env, "TOOL_UNAVAILABLE")


def test_tool_exception_becomes_a_refusal_without_leaking_its_message():
    env = run(FakeTool(raises=RuntimeError("password=hunter2 host=10.0.0.5")))
    lim = refused(env, "TOOL_UNAVAILABLE")
    assert "hunter2" not in str(env.to_dict()) and "RuntimeError" in lim.message


# ----------------------------------------------------------------------------- result without evidence
def test_rows_without_evidence_are_refused_and_not_returned():
    lim = refused(run(FakeTool(rows_with_evidence=False)), "EVIDENCE_MISSING")
    assert lim.details == {"rows_without_evidence": 1, "rows": 1}


def test_partial_results_are_guarded_too():
    refused(run(FakeTool(rows_with_evidence=False, status=ResultStatus.PARTIAL)), "EVIDENCE_MISSING")
    env = run(FakeTool(status=ResultStatus.PARTIAL))
    assert env.status is ResultStatus.PARTIAL and env.limitations


def test_result_scoped_to_a_different_building_than_requested_is_refused():
    lim = refused(run(FakeTool(building_echo="OTHER-BUILDING")), "EVIDENCE_NOT_VERIFIED")
    assert lim.details == {"issues": ["RESULT_BUILDING_MISMATCH"]}


def test_empty_results_and_tool_refusals_pass_through_with_their_own_reason():
    def empty(**arguments):
        return EnvelopeBuilder(tool="fake.tool", query_version="1", parameters=arguments, data_as_of=NOW,
                               columns=COLUMNS, rows=()).build()
    env = run(empty)
    assert env.status is ResultStatus.COMPLETE and env.rows == ()

    def unknown_building(**arguments):
        from app.boxes.analytics.impl.tools.envelope import cannot_compute
        return cannot_compute(tool="fake.tool", query_version="1", parameters=arguments,
                              limitation=Limitation(LimitationCode.INVALID_PARAMETER, "Unknown building code."))
    assert run(unknown_building).limitations[0].message == "Unknown building code."


# ----------------------------------------------------------------------------- database evidence resolution (stubbed)
def stub_factory(seen):
    @contextmanager
    def factory():
        seen.append("opened")
        yield object()
    return factory


def test_database_evidence_check_runs_with_the_trusted_building_set(monkeypatch):
    captured = {}

    class Ok:
        ok, blocking_issues = True, ()

    def fake_validate(cur, result, *, authorized_building_codes=None, **kw):
        captured["codes"] = authorized_building_codes
        return Ok()
    monkeypatch.setattr(tr, "validate_envelope_evidence", fake_validate)
    seen = []
    env = run_tool("fake.tool", GOOD, ctx("MAIN-TOWER", "ANNEX"), registry=registry_with(FakeTool()),
                   evidence_cursor_factory=stub_factory(seen))
    assert env.status is ResultStatus.COMPLETE and seen == ["opened"]
    assert captured["codes"] == frozenset({"MAIN-TOWER", "ANNEX"})


def test_unresolvable_evidence_is_refused_with_issue_codes(monkeypatch):
    class Issue:
        def __init__(self, code): self.code = code

    class Bad:
        ok, blocking_issues = False, (Issue("EVIDENCE_NOT_FOUND"), Issue("EVIDENCE_NOT_FOUND"), Issue("EVIDENCE_VALUE_MISMATCH"))
    monkeypatch.setattr(tr, "validate_envelope_evidence", lambda *a, **k: Bad())
    lim = refused(run_tool("fake.tool", GOOD, ctx("MAIN-TOWER"), registry=registry_with(FakeTool()),
                           evidence_cursor_factory=stub_factory([])), "EVIDENCE_NOT_VERIFIED")
    assert lim.details == {"issues": ["EVIDENCE_NOT_FOUND", "EVIDENCE_VALUE_MISMATCH"]}


def test_evidence_lookup_failure_fails_closed(monkeypatch):
    @contextmanager
    def broken():
        raise ConnectionError("db down")
        yield
    lim = refused(run_tool("fake.tool", GOOD, ctx("MAIN-TOWER"), registry=registry_with(FakeTool()),
                           evidence_cursor_factory=broken), "EVIDENCE_NOT_VERIFIED")
    assert lim.details == {"issues": ["EVIDENCE_LOOKUP_FAILED"]}


def test_without_a_verifier_and_without_opting_out_the_tool_is_not_even_run(monkeypatch):
    import builtins
    real_import = builtins.__import__

    def no_repo(name, *a, **k):
        if name == "app.boxes.analytics.impl.readonly":
            raise ImportError("driver missing")
        return real_import(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", no_repo)
    tool = FakeTool()
    env = run_tool("fake.tool", GOOD, ctx("MAIN-TOWER"), registry=registry_with(tool))
    refused(env, "TOOL_UNAVAILABLE")
    assert tool.calls == []


def test_every_outcome_is_an_envelope_that_serializes():
    outcomes = [run(FakeTool()), run(FakeTool(rows_with_evidence=False)), run(FakeTool(), auth=ctx()),
                run(FakeTool(), args={}), run_tool("x", None, None, registry=ToolRegistry())]
    for env in outcomes:
        assert isinstance(env, Envelope)
        data = env.to_dict()
        assert data["status"] and (data["limitations"] or data["rows"] or data["complete"])


def test_unexpected_failure_logs_locations_at_debug_but_never_the_message(caplog, monkeypatch):
    def explode(*a, **k):
        raise RuntimeError("password=hunter2 host=10.0.0.5")
    monkeypatch.setattr(tr, "_run_tool", explode)
    with caplog.at_level(logging.DEBUG, logger="anzma.analytics.tools"):
        run_tool("fake.tool", GOOD, ctx("MAIN-TOWER"))
    debug = [r for r in caplog.records if r.levelno == logging.DEBUG]
    assert len(debug) == 1 and "explode" in debug[0].getMessage() and "test_tool_runner.py:" in debug[0].getMessage()
    for r in caplog.records:
        assert "hunter2" not in r.getMessage() and "10.0.0.5" not in r.getMessage() and r.exc_info is None
