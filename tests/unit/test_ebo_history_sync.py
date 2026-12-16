"""EBO scheduled HISTORY sync (``GetHistory`` as the timestamp source), offline. Owner decision 2026-12-14.

EVIDENCE LEVEL: SIMULATOR/OFFLINE. No EBO, no real Core, no network except loopback to a fake Core. The EBO side is the REAL ``ZeepEwsClient``
(allowlist, error mapping, authentication breaker) with an injected fake invoker; every request is run through the real ``wire.request_kwargs`` so
a request that breaks the verified shape or the probe budgets (one id, exactly a one-hour window) fails the test. All ids, rows, States and mapping
rules are SYNTHETIC: the State tokens say nothing about EBO's real vocabulary, and the reply shape follows the verified WSDL element names and the
structure of the one real lab reply, not its content.

What this proves: a history instance reads only its one bound item, with GetHistory only; sends a row only with its own source timestamp and an
explicit quality rule; refuses any reply that does not name exactly the bound value item; never follows the continuation reference and never calls
such a run complete; and delivers BACKFILL batches through the shared sink. What it does NOT prove: that a real EBO's history rows are meaningful
(the lab's were all 0 with State 0, from disconnected devices), anything about a physical device, or any real Core ingestion. Core's handling of
overlapping windows (duplicate rows) and of a different value at the same time (CONFLICT) is read from code only, never run against PostgreSQL.
"""
import os
import json
import logging
from datetime import datetime, timedelta, timezone

import pytest

from connectors.ebo_ews import mapping as sm
from connectors.ebo_ews.client import HttpStatusError, OperationNotAllowed, ZeepEwsClient
from connectors.ebo_ews.connector import EboEwsConnector
from connectors.ebo_ews.registration import registration
from connectors.ebo_ews.wire import request_kwargs
from connectors.engine.errors import ConnectorError
from connectors.runtime import ConnectorRegistry, HttpCoreSink, InMemorySecretStore, InstanceConfig, RuntimeEngine
from connectors.runtime.lifecycle import RunContext
from connectors.sdk import ConnectorFailure, ErrorCategory
from connectors.sdk.conformance import check_ingest_batch
from tests.fixtures.ebo_ews.synthetic import SOURCE, approve
from tests.unit.test_ebo_history_binding import H, V, V2, recovery_doc, write_recovery
from tests.unit.test_ebo_sync import PASSWORD, Sink
from tests.unit.test_runtime_integration_offline import CORE_KEY, FakeCore, serve

NOW = datetime(2026, 12, 14, 12, 0, 0, tzinfo=timezone.utc)
ORIGIN = "lab_restored_backup"
WINDOW_START, WINDOW_END = NOW - timedelta(minutes=65), NOW - timedelta(minutes=5)           # one hour ending five minutes ago
ROWS = [NOW - timedelta(minutes=m) for m in (60, 45, 30, 15)]                               # a 15-minute trend log, all inside the window
RULES = {"0": "GOOD", "1": "UNCERTAIN"}                                                      # arbitrary test data, not EBO's vocabulary


def mapping_doc(rules=None, source_unit="C"):
    return {"format": sm.FORMAT, "source_code": SOURCE, "building_code": "MAIN-TOWER", "origin": ORIGIN,
            "inventory_snapshot_ref": "sha256:" + "ab" * 32, "alarm_sources": [], "review": {"status": "draft"},
            "points": [{"point_external_id": V, "asset_external_id": "00/Synth/Plant/Asset1", "metric_code": "temperature",
                        "source_unit": source_unit, "conversion": "identity_C", "quality_rules": dict(RULES if rules is None else rules)}]}


def hrow(ts, value="20.5", state=0):
    return {"Value": value, "State": state, "TimeStamp": ts}


def reply(rows=None, item=V, unit="none", more=False, ref=None):
    rows = [hrow(t) for t in ROWS] if rows is None else rows
    return {"GetHistoryResponseStatus": {"MoreDataAvailable": more, "MoreDataRef": ref, "TimeFrom": WINDOW_START, "TimeTo": WINDOW_END},
            "GetHistoryHistoryRecords": {"ValueItemId": item, "Unit": unit, "Type": "double", "List": {"HistoryRecord": rows}, "Metadata": None},
            "version": "1.2"}


class HistEws:
    """Fake SOAP invoker for GetHistory. ``responses`` are consumed one per request (the last repeats); an Exception in ``steps`` is raised."""

    def __init__(self, responses=None, steps=None):
        self.responses = list(responses) if responses else [reply()]
        self.steps = list(steps or [])
        self.requests: list = []
        self.operations: list[str] = []

    def __call__(self, operation, payload):
        self.operations.append(operation)
        if operation == "GetWebServiceInformation":
            return {"GetWebServiceInformationSystem": {"Name": "Srv", "Id": "00/Srv"}, "version": "1.2"}
        request = payload["ops_request"]
        request_kwargs(request)                                  # the verified shape and the probe budgets (one id, exactly one hour)
        self.requests.append(request)
        if self.steps:
            step = self.steps.pop(0)
            if step is not None:
                raise step
        return self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]


def history_settings(tmp_path, *, rules=None, doc=None, mapping_approved=True, recovery=None, sha=None, **extra):
    mp = tmp_path / "map.json"
    d = doc or mapping_doc(rules)
    mp.write_text(json.dumps(approve(d) if mapping_approved else d))
    rpath, rsha = write_recovery(tmp_path, recovery)
    return {"base_url": "https://ebo.example", "user": "svc", "mapping_path": str(mp), "origin": ORIGIN, "source_code": SOURCE,
            "history_recovery_path": str(rpath), "history_recovery_sha256": sha or rsha, **extra}, rsha


def make(tmp_path, ews, **kw):
    settings, sha = history_settings(tmp_path, **kw)
    reg = registration(client_factory=lambda c: ZeepEwsClient(c, invoker=ews, extra_operations=frozenset({"GetHistory"})))
    connector = reg.build(settings, {"password": PASSWORD})
    return reg.build_sync(connector, settings), connector, Sink(), sha


def run(job, sink, now=NOW, cancelled=lambda: False):
    return job(RunContext("ebo-h", now, sink, cancelled, None))


def records(sink):
    return [r for b in sink.batches for r in b["records"]]


# ================================================================================================================ settings and gates
def test_the_history_settings_come_together_with_the_sync_settings_and_a_pinned_hash(tmp_path):
    reg = registration()
    base = {"base_url": "https://ebo.example", "user": "svc", "mapping_path": "m.json", "origin": ORIGIN, "source_code": SOURCE}
    good = {"history_recovery_path": "r.json", "history_recovery_sha256": "a" * 64}
    reg.validate_settings({**base, **good})
    for missing in good:
        with pytest.raises(ValueError, match="together"):
            reg.validate_settings({**base, **{k: v for k, v in good.items() if k != missing}})
    with pytest.raises(ValueError, match="also needs"):
        reg.validate_settings({"base_url": "https://ebo.example", "user": "svc", **good})
    for bad in ("A" * 64, "a" * 63, "a" * 65, "zz" * 32, "", None):
        with pytest.raises(ValueError):
            reg.validate_settings({**base, **good, "history_recovery_sha256": bad})
    with pytest.raises(ValueError):
        reg.validate_settings({**base, **good, "history_recovery_path": " "})


def test_the_default_client_of_a_history_instance_is_enabled_for_gethistory_and_nothing_else():
    reg = registration()
    settings = {"base_url": "https://ebo.example", "user": "svc", "mapping_path": "m.json", "origin": ORIGIN, "source_code": SOURCE,
                "history_recovery_path": "r.json", "history_recovery_sha256": "a" * 64}
    client = reg.build(settings, {"password": PASSWORD})._client
    assert isinstance(client, ZeepEwsClient) and client._extra == frozenset({"GetHistory"})
    for operation in ("GetValues", "GetAlarmEvents", "SetValues", "Subscribe", "AcknowledgeAlarmEvents"):
        with pytest.raises(OperationNotAllowed):
            client._send(operation, {})


@pytest.mark.parametrize("what", ["modified_recovery", "wrong_recovery_origin", "missing_recovery", "mapping_lacks_the_value_item",
                                  "draft_mapping", "mapping_origin_differs"])
def test_a_bad_binding_or_mapping_fails_at_start_before_any_ebo_request(tmp_path, what):
    ews = HistEws()
    kw = {}
    if what == "wrong_recovery_origin":
        kw["recovery"] = recovery_doc(origin="live_customer_site")
    if what == "mapping_lacks_the_value_item":
        d = mapping_doc()
        d["points"][0]["point_external_id"] = V2
        kw["doc"] = d
    if what == "draft_mapping":
        kw["mapping_approved"] = False
    if what == "mapping_origin_differs":
        d = mapping_doc()
        d["origin"] = "live_customer_site"
        kw["doc"] = d
    settings, _sha = history_settings(tmp_path, **kw)
    if what == "modified_recovery":
        with open(settings["history_recovery_path"], "a") as handle:
            handle.write(" ")
    if what == "missing_recovery":
        settings["history_recovery_path"] = str(tmp_path / "nope.json")
    reg = registration(client_factory=lambda c: ZeepEwsClient(c, invoker=ews, extra_operations=frozenset({"GetHistory"})))
    connector = reg.build(settings, {"password": PASSWORD})
    with pytest.raises((ValueError, OSError)):
        reg.build_sync(connector, settings)
    assert ews.operations == []


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes, symlinks or locking (Linux only)")
def test_a_recovery_file_that_is_a_symlink_is_refused(tmp_path):
    settings, _ = history_settings(tmp_path)
    link = tmp_path / "link.json"
    link.symlink_to(settings["history_recovery_path"])
    settings["history_recovery_path"] = str(link)
    ews = HistEws()
    reg = registration(client_factory=lambda c: ZeepEwsClient(c, invoker=ews, extra_operations=frozenset({"GetHistory"})))
    with pytest.raises(ValueError):
        reg.build_sync(reg.build(settings, {"password": PASSWORD}), settings)
    assert ews.operations == []


# ================================================================================================================ the request
def test_one_getHistory_request_for_the_bound_item_over_a_one_hour_window_ending_five_minutes_ago(tmp_path):
    ews = HistEws()
    job, _c, sink, _sha = make(tmp_path, ews)
    run(job, sink)
    assert ews.operations == ["GetHistory"] and len(ews.requests) == 1                          # no GetValues, no discovery, no second page
    request = ews.requests[0]
    assert request.ids == (H,) and request.window_start == WINDOW_START and request.window_end == WINDOW_END
    assert request.window_end - request.window_start == timedelta(hours=1)


def test_each_run_asks_for_a_fresh_fixed_window_and_resends_overlapping_rows_without_deduplicating(tmp_path):
    """Documented, not hidden: there is no watermark. Overlap is left to Core (identical rows are 'duplicate'; a different value at the same time
    is a CONFLICT): code-read only, never run against PostgreSQL."""
    ews = HistEws()
    job, _c, sink, _sha = make(tmp_path, ews)
    run(job, sink)
    run(job, sink, now=NOW + timedelta(minutes=15))
    assert [r.window_end for r in ews.requests] == [WINDOW_END, WINDOW_END + timedelta(minutes=15)]
    first, second = sink.batches
    assert {r["observed_at"] for r in first["records"]} == {r["observed_at"] for r in second["records"]}     # the same four rows again


# ================================================================================================================ what is delivered
def test_a_good_window_delivers_one_backfill_batch_with_the_rows_own_timestamps_in_utc(tmp_path):
    local = (ROWS[0]).astimezone(timezone(timedelta(hours=2)))                                  # the SAME instant as ROWS[0], expressed at +02:00
    ews = HistEws([reply([hrow(local, "20.5", 0), hrow(ROWS[1], "21.5", 1), hrow(ROWS[2], "22.5", 0), hrow(ROWS[3], "23.5", 0)])])
    job, _c, sink, sha = make(tmp_path, ews)
    outcome = run(job, sink)
    assert outcome.complete is True and outcome.batches_sent == 1 and "read=4 mapped=4" in outcome.detail and "problems={}" in outcome.detail
    batch = sink.batches[0]
    assert batch["contract_version"] == "1.0" and batch["delivery_mode"] == "BACKFILL" and batch["building_code"] == "MAIN-TOWER"
    assert batch["source"] == {"source_code": SOURCE, "connector": {"name": "anzma.ebo-ews", "version": "0.1.0"}}
    assert check_ingest_batch(batch) == []
    got = sorted(batch["records"], key=lambda r: r["observed_at"])
    assert [r["observed_at"] for r in got] == [t.strftime("%Y-%m-%dT%H:%M:%SZ") for t in ROWS]       # each row's OWN time, in UTC
    assert "2026-12-14T12:00:00Z" not in {r["observed_at"] for r in got}                              # the retrieval time is never an observation time
    assert [r["value"] for r in got] == [20.5, 21.5, 22.5, 23.5] and [r["quality"] for r in got] == ["GOOD", "UNCERTAIN", "GOOD", "GOOD"]
    meta = got[0]["source_metadata"]
    assert meta["point_id"] == V and meta["retrieval_history_item_id"] == H and meta["retrieval_binding_sha256"] == sha   # V is the point, H only evidence
    assert meta["retrieved_at"] == "2026-12-14T12:00:00Z" and meta["read_kind"] == "history" and meta["evidence_origin"] == ORIGIN
    assert got[0]["asset"] == {"external_id": "00/Synth/Plant/Asset1"} and got[0]["unit"] == "C" and got[0]["metric_code"] == "temperature"


def test_rows_without_a_usable_source_time_state_rule_or_number_are_not_sent(tmp_path):
    rows = [hrow(None), hrow(datetime(2026, 12, 14, 11, 0, 0)), hrow(ROWS[1], "21", 9), hrow(ROWS[2], "On", 0), hrow(ROWS[3], "23.5", 0)]
    job, _c, sink, _sha = make(tmp_path, HistEws([reply(rows)]))
    outcome = run(job, sink)
    assert [r["value"] for r in records(sink)] == [23.5] and outcome.complete is False
    for reason in ("timestamp_unavailable", "timestamp_zone_unknown", "quality_unmapped", "value_not_numeric"):
        assert f"'{reason}': 1" in outcome.detail


def test_until_the_owner_approves_a_state_rule_nothing_is_sent_even_for_rows_that_look_fine(tmp_path):
    """The mapping has no rule for State 0 (the only State the lab ever returned): every row is dropped, never defaulted to GOOD."""
    job, _c, sink, _sha = make(tmp_path, HistEws(), rules={"1": "GOOD"})
    outcome = run(job, sink)
    assert sink.batches == [] and "'quality_unmapped': 4" in outcome.detail and outcome.complete is False


def test_the_lab_shaped_reply_is_delivered_only_as_far_as_the_rules_allow_and_is_never_called_complete(tmp_path):
    """Values 0, State 0, unit 'none', and MoreDataAvailable=false with a MoreDataRef present (the real lab reply structure)."""
    rows = [hrow(t, "0", 0) for t in ROWS]
    job, _c, sink, _sha = make(tmp_path, HistEws([reply(rows, more=False, ref="460096675174619888")]))
    outcome = run(job, sink)
    assert outcome.complete is False and "all_pages=False" in outcome.detail and "pagination_contradiction=True" in outcome.detail
    assert len(records(sink)) == 4                       # these rows ARE what the (test) rule says: that rule is the owner's open State decision


def test_more_data_available_is_recorded_not_followed_and_the_run_is_incomplete(tmp_path):
    ews = HistEws([reply(more=True, ref="r1")])
    job, _c, sink, _sha = make(tmp_path, ews)
    outcome = run(job, sink)
    assert len(ews.requests) == 1 and outcome.complete is False and "all_pages=False" in outcome.detail and len(records(sink)) == 4


def test_a_unit_that_differs_from_the_mapping_drops_the_rows(tmp_path):
    job, _c, sink, _sha = make(tmp_path, HistEws([reply(unit="degF")]))
    outcome = run(job, sink)
    assert sink.batches == [] and "'source_unit_mismatch': 4" in outcome.detail and outcome.complete is False


def test_an_empty_window_is_not_an_error_and_sends_nothing(tmp_path):
    job, _c, sink, _sha = make(tmp_path, HistEws([reply([])]))
    outcome = run(job, sink)
    assert sink.batches == [] and outcome.batches_sent == 0 and "read=0" in outcome.detail and outcome.complete is True


def test_the_history_read_helper_refuses_other_operations_clients_that_cannot_read_and_clients_not_enabled():
    from connectors.ebo_ews.config import EboConfig
    from connectors.ebo_ews.live import read_history
    from connectors.ebo_ews.ops_request import OpsRequest, build_history_request
    config = EboConfig("https://ebo.example", "u", "p")
    enabled = ZeepEwsClient(config, invoker=HistEws(), extra_operations=frozenset({"GetHistory"}))
    request = build_history_request(H, NOW)[0]
    wrong_operation = OpsRequest("GetValues", ids=(V,), single=True)
    with pytest.raises(ConnectorFailure) as raised:
        read_history(enabled, wrong_operation)                                                   # never sends a GetValues through the history read
    assert raised.value.category is ErrorCategory.UNCLASSIFIED
    with pytest.raises(ConnectorFailure) as raised:
        read_history(object(), request)
    assert raised.value.category is ErrorCategory.UNSUPPORTED_CAPABILITY
    not_enabled = ZeepEwsClient(config, invoker=HistEws(), extra_operations=frozenset({"GetValues"}))
    with pytest.raises(ConnectorFailure) as raised:
        read_history(not_enabled, request)
    assert raised.value.category is ErrorCategory.UNSUPPORTED_CAPABILITY


# ================================================================================================================ replies that must be refused
@pytest.mark.parametrize("bad", [reply(item=V2), reply(item="03/Synth/Plant/Asset1/TrendLog"), reply(item="11/Synth/Plant/Other/Temp"),
                                 {"GetHistoryHistoryRecords": {"List": {"HistoryRecord": [hrow(ROWS[0])]}}}])
def test_a_reply_for_any_other_item_or_without_one_is_refused_as_a_protocol_failure_and_nothing_is_sent(tmp_path, bad):
    job, _c, sink, _sha = make(tmp_path, HistEws([bad]))
    with pytest.raises(ConnectorFailure) as raised:
        run(job, sink)
    assert raised.value.category is ErrorCategory.PROTOCOL and raised.value.retryable is False and sink.batches == []


# ================================================================================================================ failures
@pytest.mark.parametrize("fault,category,retryable", [(TimeoutError(), ErrorCategory.TIMEOUT, True),
                                                      (HttpStatusError(500), ErrorCategory.CONNECTION, True),
                                                      (OSError("refused"), ErrorCategory.CONNECTION, True)])
def test_transport_failures_are_classified(tmp_path, fault, category, retryable):
    job, _c, sink, _sha = make(tmp_path, HistEws(steps=[fault]))
    with pytest.raises(ConnectorFailure) as raised:
        run(job, sink)
    assert raised.value.category is category and raised.value.retryable is retryable and sink.batches == []


def test_a_rejected_login_stops_at_once_and_keeps_the_breaker_open(tmp_path):
    ews = HistEws(steps=[HttpStatusError(401)])
    job, connector, sink, _sha = make(tmp_path, ews)
    with pytest.raises(ConnectorFailure) as raised:
        run(job, sink)
    assert raised.value.category is ErrorCategory.AUTHENTICATION and raised.value.retryable is False and connector.tripped is True
    with pytest.raises(ConnectorFailure) as again:
        run(job, sink)
    assert again.value.category is ErrorCategory.AUTHENTICATION and len(ews.requests) == 1


def test_a_run_cancelled_before_the_request_sends_nothing(tmp_path):
    ews = HistEws()
    job, _c, sink, _sha = make(tmp_path, ews)
    outcome = run(job, sink, cancelled=lambda: True)
    assert ews.requests == [] and sink.batches == [] and outcome.complete is False and "cancelled" in outcome.detail


def test_core_rejecting_a_row_for_example_a_conflict_fails_the_run_loudly(tmp_path):
    job, _c, _s, _sha = make(tmp_path, HistEws())
    with pytest.raises(ConnectorError) as raised:
        run(job, Sink(rejected=1))
    assert raised.value.category is ErrorCategory.CORE_REJECTED


def test_a_core_outage_propagates_and_no_core_connection_is_a_configuration_error(tmp_path):
    job, _c, _s, _sha = make(tmp_path, HistEws())

    class Down:
        def submit(self, batch):
            raise ConnectorFailure(ErrorCategory.CONNECTION, "Core ingestion request failed")
    with pytest.raises(ConnectorFailure) as raised:
        run(job, Down())
    assert raised.value.category is ErrorCategory.CONNECTION
    with pytest.raises(ConnectorError, match="no Core connection"):
        run(job, None)


def test_the_password_never_appears_in_failures_outcomes_batches_or_logs(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    leaky = HistEws(steps=[RuntimeError(f"auth https://svc:{PASSWORD}@ebo.example Digest response={PASSWORD}")])
    job, connector, sink, _sha = make(tmp_path, leaky)
    with pytest.raises(ConnectorFailure) as raised:
        run(job, sink)
    text = str(raised.value) + repr(raised.value.diagnostics) + repr(connector) + repr(job) + "\n".join(r.getMessage() for r in caplog.records)
    ok_dir = tmp_path / "ok"
    ok_dir.mkdir()
    ok_job, _c, ok_sink, _s = make(ok_dir, HistEws())
    text += run(ok_job, ok_sink).detail + json.dumps(ok_sink.batches)
    assert PASSWORD not in text


# ================================================================================================================ through the real runtime
@pytest.fixture
def world(tmp_path):
    FakeCore.batches, FakeCore.mode, FakeCore.auth = [], "ok", []
    core, url = serve(FakeCore)
    ews = HistEws()
    registry = ConnectorRegistry()
    registry.register(registration(client_factory=lambda c: ZeepEwsClient(c, invoker=ews, extra_operations=frozenset({"GetHistory"}))))
    engine = RuntimeEngine(registry, InMemorySecretStore({"ebo-pass": PASSWORD}), HttpCoreSink(url, CORE_KEY), clock=lambda: NOW)

    def add(instance_id, settings):
        return engine.add_instance(InstanceConfig(instance_id, "anzma.ebo-ews", settings, {"password": "ebo-pass"}, 900.0))
    engine.ews, engine.add = ews, add
    yield engine
    engine.shutdown()
    core.shutdown()
    core.server_close()


def test_a_scheduled_history_run_delivers_backfill_rows_through_the_shared_runtime_and_sink(world, tmp_path):
    settings, _ = history_settings(tmp_path)
    world.add("ebo-h", settings)
    world.start("ebo-h")
    assert world.status("ebo-h")["mode"] == "sync"
    result = [f.result(timeout=20) for f in world.tick(NOW)][0]
    assert result["ok"] is True and result["complete"] is True
    assert len(FakeCore.batches) == 1 and FakeCore.batches[0]["delivery_mode"] == "BACKFILL" and len(FakeCore.batches[0]["records"]) == 4
    assert check_ingest_batch(FakeCore.batches[0]) == [] and set(FakeCore.auth) == {"Bearer " + CORE_KEY}
    assert set(world.ews.operations) <= {"GetWebServiceInformation", "GetHistory"} and PASSWORD not in json.dumps(world.statuses(), default=str)


def test_without_an_approved_state_rule_the_runtime_run_is_ok_but_incomplete_and_core_receives_nothing(world, tmp_path):
    settings, _ = history_settings(tmp_path, rules={"1": "GOOD"})
    world.add("ebo-h", settings)
    world.start("ebo-h")
    result = [f.result(timeout=20) for f in world.tick(NOW)][0]
    assert result["ok"] is True and result["complete"] is False and FakeCore.batches == []


def test_a_modified_recovery_file_fails_the_instance_before_any_history_request(world, tmp_path):
    settings, _ = history_settings(tmp_path)
    with open(settings["history_recovery_path"], "a") as handle:
        handle.write(" ")
    world.add("ebo-h", settings)
    with pytest.raises(Exception):
        world.start("ebo-h")
    assert world.status("ebo-h")["state"] == "FAILED" and world.ews.requests == [] and FakeCore.batches == []


def test_a_reply_for_the_wrong_item_opens_the_circuit_and_sends_nothing(world, tmp_path):
    world.ews.responses = [reply(item=V2)]
    settings, _ = history_settings(tmp_path)
    world.add("ebo-h", settings)
    world.start("ebo-h")
    result = [f.result(timeout=20) for f in world.tick(NOW)][0]
    assert result["ok"] is False and world.status("ebo-h")["state"] == "FAILED" and FakeCore.batches == []


def test_the_manifest_and_descriptor_still_claim_no_operational_capability():
    reg = registration()
    assert list(reg.manifest.capabilities) == ["discovery.assets"] and reg.descriptor.timestamps.source == "unknown"
    assert not hasattr(EboEwsConnector, "read_current") and not hasattr(EboEwsConnector, "read_telemetry")
