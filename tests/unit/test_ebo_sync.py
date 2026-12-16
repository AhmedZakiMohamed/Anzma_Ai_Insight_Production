"""EBO scheduled current-value sync (``live.py``, the connector's ``read_values`` and the registration's ``build_sync``), offline.

EVIDENCE LEVEL: SIMULATOR/OFFLINE. Nothing here contacts an EBO server, Core or any network except loopback to a fake Core. The EBO side is
the REAL ``ZeepEwsClient`` (allowlist, error mapping, authentication breaker) with an injected fake invoker that stands in for SOAP; the
invoker runs every request through the real ``wire.request_kwargs`` so a request that breaks the verified shape or the probe budgets fails
the test. All ids, values, States and mapping rules are SYNTHETIC test data: the State tokens ("0", "1") say NOTHING about EBO's real
vocabulary, and no real EBO response shape beyond the verified WSDL element names is claimed.

What this proves: the sync reads only mapped ids with GetValues, sends only what carries a source timestamp and an explicit quality rule,
counts everything else, separates "EBO answered with per-id errors" from "our transport failed", and delivers through the shared sink.
What it does NOT prove: that a real EBO returns timestamps or a usable State, anything about field devices, or any real Core ingestion.
"""
import json
import logging
from datetime import datetime, timedelta, timezone

import pytest

from connectors.ebo_ews import mapping as sm
from connectors.ebo_ews.client import HttpStatusError, OperationNotAllowed, ZeepEwsClient
from connectors.ebo_ews.config import EboConfig
from connectors.ebo_ews.connector import EboEwsConnector
from connectors.ebo_ews.live import MAX_POINTS, plan_requests, read_values
from connectors.ebo_ews.ops_request import OpsRequest
from connectors.ebo_ews.registration import registration
from connectors.ebo_ews.wire import request_kwargs
from connectors.engine.errors import ConnectorError
from connectors.runtime import ConnectorRegistry, HttpCoreSink, InMemorySecretStore, InstanceConfig, RuntimeEngine
from connectors.runtime.lifecycle import RunContext
from connectors.sdk import ConnectorFailure, ErrorCategory
from connectors.sdk.conformance import check_ingest_batch
from tests.fixtures.ebo_ews.synthetic import SOURCE, approve
from tests.unit.test_runtime_integration_offline import CORE_KEY, FakeCore, serve

NOW = datetime(2026, 12, 14, 12, 0, 0, tzinfo=timezone.utc)
SAMPLE = datetime(2026, 12, 14, 11, 59, 30, tzinfo=timezone.utc)
ORIGIN = "lab_restored_backup"
PASSWORD = "CANARY-EBO-PASSWORD-q1w2e3"
RULES = {"0": "GOOD", "1": "UNCERTAIN"}          # arbitrary test data, not EBO's vocabulary


def pid(n):
    return f"01/Synth/Plant/Asset{n}/Temp"


def mapping_doc(n=7, rules=None, origin=ORIGIN, source=SOURCE):
    doc = {"format": sm.FORMAT, "source_code": source, "building_code": "MAIN-TOWER", "origin": origin,
           "inventory_snapshot_ref": "sha256:" + "ab" * 32, "alarm_sources": [], "review": {"status": "draft"},
           "points": [{"point_external_id": pid(i), "asset_external_id": f"00/Synth/Plant/Asset{i}", "metric_code": "temperature",
                       "source_unit": "C", "conversion": "identity_C", "quality_rules": dict(RULES if rules is None else rules)}
                      for i in range(1, n + 1)]}
    return doc


def write_mapping(tmp_path, doc, approved=True, name="map.json"):
    path = tmp_path / name
    path.write_text(json.dumps(approve(doc) if approved else doc))
    return str(path)


def settings_for(path, **extra):
    return {"base_url": "https://ebo.example", "user": "svc", "mapping_path": path, "origin": ORIGIN, "source_code": SOURCE, **extra}


def vitem(i, value="20.5", state=0, ts=SAMPLE):
    return {"Id": i, "State": state, "Value": value, "TimeStamp": ts}


class Ews:
    """Fake SOAP invoker. ``per_id`` maps an id to ("ok", value, state, ts) | ("error", code) | ("omit",); ``steps`` is a list consumed one per
    request: an Exception to raise, or None to answer normally. Every request is validated by the real wire request builder."""

    def __init__(self, *, per_id=None, steps=None, extra_items=()):
        self.per_id, self.steps, self.extra_items = dict(per_id or {}), list(steps or []), list(extra_items)
        self.requests: list[tuple[str, ...]] = []
        self.operations: list[str] = []

    def __call__(self, operation, payload):
        self.operations.append(operation)
        if operation == "GetWebServiceInformation":
            return {"GetWebServiceInformationSystem": {"Name": "Srv", "Id": "00/Srv"}, "version": "1.2"}
        request = payload["ops_request"]
        request_kwargs(request)                              # the verified shape and the probe budgets
        self.requests.append(tuple(request.ids))
        step = self.steps.pop(0) if self.steps else None
        if step is not None:
            raise step
        items, errors = [], []
        for i in request.ids:
            kind = self.per_id.get(i, ("ok",))
            if kind[0] == "ok":
                items.append(vitem(i, *(kind[1:] or ())) if len(kind) > 1 else vitem(i))
            elif kind[0] == "error":
                errors.append({"Id": i, "Message": kind[1]})
        items.extend(self.extra_items)
        return {"GetValuesItems": {"ValueItem": items}, "GetValuesErrorResults": {"ErrorResult": errors} if errors else None, "version": "1.2"}

    @property
    def flat(self):
        return [i for r in self.requests for i in r]


class Sink:
    def __init__(self, rejected=0):
        self.batches, self.rejected = [], rejected

    def submit(self, batch):
        self.batches.append(batch)
        n = len(batch["records"])
        return {"batch_id": batch["batch_id"], "status": "ACCEPTED", "counts": {"received": n, "accepted": n - self.rejected, "rejected": self.rejected}}


def make(tmp_path, ews, *, n=7, doc=None, sleep=None, **extra):
    """(job, connector, sink) built through the real registration with the real client and a fake invoker."""
    path = write_mapping(tmp_path, doc or mapping_doc(n))
    settings = settings_for(path, **extra)
    holder = {}

    def factory(config):
        holder["client"] = ZeepEwsClient(config, invoker=ews, extra_operations=frozenset({"GetValues"}))
        return holder["client"]
    reg = registration(client_factory=factory)
    connector = reg.build(settings, {"password": PASSWORD})
    if sleep is not None:
        connector._sleep = sleep
    job = reg.build_sync(connector, settings)
    return job, connector, Sink()


def run(job, sink, cancelled=lambda: False):
    return job(RunContext("ebo-1", NOW, sink, cancelled, None))


def records(sink):
    return [r for b in sink.batches for r in b["records"]]


# ================================================================================================================ registration and gates
def test_without_the_sync_settings_the_instance_is_monitored_only(tmp_path):
    reg = registration()
    settings = {"base_url": "https://ebo.example", "user": "svc"}
    reg.validate_settings(settings)
    assert reg.build_sync(reg.build(settings, {"password": PASSWORD}), settings) is None
    assert reg.build(settings, {"password": PASSWORD})._client._extra == frozenset()                    # discovery operations only


def test_the_sync_settings_must_come_together_and_be_valid(tmp_path):
    reg = registration()
    base = {"base_url": "https://ebo.example", "user": "svc"}
    full = {"mapping_path": "m.json", "origin": ORIGIN, "source_code": SOURCE}
    reg.validate_settings({**base, **full})
    for missing in full:
        with pytest.raises(ValueError, match="together"):
            reg.validate_settings({**base, **{k: v for k, v in full.items() if k != missing}})
    for key in full:
        with pytest.raises(ValueError):
            reg.validate_settings({**base, **full, key: "  "})
    with pytest.raises(ValueError, match="evidence origin"):
        reg.validate_settings({**base, **full, "origin": "production-ish"})


def test_with_a_sync_configured_the_default_client_is_enabled_for_getvalues_and_nothing_else(tmp_path):
    reg = registration()
    connector = reg.build(settings_for("m.json"), {"password": PASSWORD})
    client = connector._client
    assert isinstance(client, ZeepEwsClient) and client._extra == frozenset({"GetValues"})
    for operation in ("GetHistory", "GetAlarmEvents", "SetValues", "Subscribe", "AcknowledgeAlarmEvents"):
        with pytest.raises(OperationNotAllowed):
            client._send(operation, {})


@pytest.mark.parametrize("make_doc,approved,error", [
    (lambda: mapping_doc(), False, sm.MappingNotApproved),                                             # a draft
    (lambda: mapping_doc(origin="live_site"), True, sm.MappingError),                                  # declared origin differs
    (lambda: mapping_doc(source="OTHER-SOURCE"), True, sm.MappingError)])                              # declared source differs
def test_a_draft_or_mismatched_mapping_fails_before_any_ebo_request(tmp_path, make_doc, approved, error):
    ews = Ews()
    path = write_mapping(tmp_path, make_doc(), approved=approved)
    reg = registration(client_factory=lambda c: ZeepEwsClient(c, invoker=ews, extra_operations=frozenset({"GetValues"})))
    settings = settings_for(path)
    connector = reg.build(settings, {"password": PASSWORD})
    with pytest.raises(error):
        reg.build_sync(connector, settings)
    assert ews.operations == []


def test_a_mapping_changed_after_approval_is_refused(tmp_path):
    doc = approve(mapping_doc())
    doc["points"][0]["quality_rules"]["0"] = "BAD"
    path = tmp_path / "m.json"
    path.write_text(json.dumps(doc))
    reg = registration(client_factory=lambda c: ZeepEwsClient(c, invoker=Ews(), extra_operations=frozenset({"GetValues"})))
    settings = settings_for(str(path))
    with pytest.raises(sm.MappingNotApproved):
        reg.build_sync(reg.build(settings, {"password": PASSWORD}), settings)


def test_a_mapping_over_the_point_limit_is_refused(tmp_path):
    reg = registration(client_factory=lambda c: ZeepEwsClient(c, invoker=Ews(), extra_operations=frozenset({"GetValues"})))
    path = write_mapping(tmp_path, mapping_doc(MAX_POINTS + 1))
    settings = settings_for(path)
    with pytest.raises(ValueError, match="more than"):
        reg.build_sync(reg.build(settings, {"password": PASSWORD}), settings)


# ================================================================================================================ the read path
def test_requests_are_five_ids_then_singles_and_each_fits_the_verified_shape():
    ids = tuple(pid(i) for i in range(1, 13))
    requests = plan_requests(ids)
    assert [len(r.ids) for r in requests] == [5, 5, 1, 1] and [r.single for r in requests] == [False, False, True, True]
    assert tuple(i for r in requests for i in r.ids) == ids
    for r in requests:
        request_kwargs(r)                                                                 # raises if it breaks the probe budget
    assert [len(r.ids) for r in plan_requests(ids[:5])] == [5] and plan_requests(ids[:1])[0].single is True


def test_the_read_ids_are_exactly_the_mapped_points_and_only_getvalues_is_sent(tmp_path):
    ews = Ews()
    job, _connector, sink = make(tmp_path, ews)
    run(job, sink)
    assert sorted(ews.flat) == sorted(pid(i) for i in range(1, 8)) and set(ews.operations) == {"GetValues"}


def test_a_good_read_delivers_one_contract_1_0_batch_with_the_source_time_in_utc(tmp_path):
    local = datetime(2026, 12, 14, 13, 59, 30, tzinfo=timezone(timedelta(hours=2)))           # the SAME instant as SAMPLE, expressed at +02:00
    ews = Ews(per_id={pid(1): ("ok", "21.5", 0, local), pid(2): ("ok", "22.5", 1, SAMPLE)})
    job, _connector, sink = make(tmp_path, ews)
    outcome = run(job, sink)
    assert outcome.complete is True and outcome.batches_sent == 1 and "problems={}" in outcome.detail
    batch = sink.batches[0]
    assert batch["contract_version"] == "1.0" and batch["delivery_mode"] == "LIVE" and batch["building_code"] == "MAIN-TOWER"
    assert batch["source"] == {"source_code": SOURCE, "connector": {"name": "anzma.ebo-ews", "version": "0.1.0"}}
    assert check_ingest_batch(batch) == [] and len(batch["records"]) == 7
    by_asset = {r["asset"]["external_id"]: r for r in batch["records"]}
    first, second = by_asset["00/Synth/Plant/Asset1"], by_asset["00/Synth/Plant/Asset2"]
    assert first["value"] == 21.5 and first["unit"] == "C" and first["metric_code"] == "temperature" and first["quality"] == "GOOD"
    assert first["observed_at"] == "2026-12-14T11:59:30Z"                                      # the SOURCE time converted to UTC
    assert second["quality"] == "UNCERTAIN"
    meta = first["source_metadata"]
    assert meta["point_id"] == pid(1) and meta["evidence_origin"] == ORIGIN and meta["mapping_digest"].startswith("sha256:")
    assert meta["retrieved_at"] == "2026-12-14T12:00:00Z" and meta["read_kind"] == "current_value"    # retrieval time is evidence, not observed_at


def test_readings_without_a_source_timestamp_send_nothing_and_the_retrieval_time_is_never_used(tmp_path):
    """The shape every item had in the restored lab ('TimeStamp': None): nothing may reach Core."""
    ews = Ews(per_id={pid(i): ("ok", "0", 0, None) for i in range(1, 8)})
    job, _connector, sink = make(tmp_path, ews)
    outcome = run(job, sink)
    assert sink.batches == [] and outcome.batches_sent == 0 and outcome.complete is False
    assert "read=7" in outcome.detail and "mapped=0" in outcome.detail and "'timestamp_unavailable': 7" in outcome.detail


def test_a_timestamp_without_a_zone_is_not_sent(tmp_path):
    naive = datetime(2026, 12, 14, 11, 59, 30)
    ews = Ews(per_id={pid(1): ("ok", "20", 0, naive)})
    job, _c, sink = make(tmp_path, ews, n=1)
    outcome = run(job, sink)
    assert sink.batches == [] and "'timestamp_zone_unknown': 1" in outcome.detail


def test_a_state_without_an_explicit_quality_rule_is_not_sent_and_never_becomes_good(tmp_path):
    ews = Ews(per_id={pid(1): ("ok", "20", 9, SAMPLE), pid(2): ("ok", "20", 0, SAMPLE)})
    job, _c, sink = make(tmp_path, ews, n=2)
    outcome = run(job, sink)
    assert [r["asset"]["external_id"] for r in records(sink)] == ["00/Synth/Plant/Asset2"]
    assert "'quality_unmapped': 1" in outcome.detail and outcome.complete is False


def test_a_missing_state_is_not_sent(tmp_path):
    ews = Ews(per_id={pid(1): ("ok", "20", None, SAMPLE)})
    job, _c, sink = make(tmp_path, ews, n=1)
    assert sink.batches == [] and "'quality_unmapped': 1" in run(job, sink).detail


def test_a_value_that_is_not_a_finite_number_is_not_sent(tmp_path):
    ews = Ews(per_id={pid(1): ("ok", "On", 0, SAMPLE), pid(2): ("ok", "nan", 0, SAMPLE), pid(3): ("ok", "20", 0, SAMPLE)})
    job, _c, sink = make(tmp_path, ews, n=3)
    outcome = run(job, sink)
    assert [r["value"] for r in records(sink)] == [20.0] and "'value_not_numeric': 2" in outcome.detail


def test_per_id_errors_that_ebo_reports_are_counted_as_ebo_speaking_and_the_rest_is_delivered(tmp_path):
    ews = Ews(per_id={pid(2): ("error", "TIMEOUT"), pid(3): ("error", "INVALID_ID")})
    job, _c, sink = make(tmp_path, ews, n=5)
    outcome = run(job, sink)
    assert len(records(sink)) == 3 and outcome.complete is False and outcome.batches_sent == 1
    assert "'ebo_timeout': 1" in outcome.detail and "'ebo_invalid_id': 1" in outcome.detail
    assert "request_timeout" not in outcome.detail and "transport_error" not in outcome.detail      # our transport did not fail


def test_every_id_timing_out_inside_ebo_is_not_a_connector_failure(tmp_path):
    """EBO answered (HTTP 200) with a per-id TIMEOUT for each: the link is fine, the points are Unknown. Nothing is sent, nothing raises."""
    ews = Ews(per_id={pid(i): ("error", "TIMEOUT") for i in range(1, 8)})
    job, connector, sink = make(tmp_path, ews)
    outcome = run(job, sink)
    assert sink.batches == [] and outcome.complete is False and "'ebo_timeout': 7" in outcome.detail and connector.tripped is False


def test_ids_ebo_silently_omits_or_returns_unasked_are_counted_and_never_used(tmp_path):
    ews = Ews(per_id={pid(2): ("omit",)}, extra_items=[vitem("01/Synth/Plant/Other/Temp")])
    job, _c, sink = make(tmp_path, ews, n=5)
    outcome = run(job, sink)
    assert len(records(sink)) == 4 and "'not_returned': 1" in outcome.detail and "'unrequested': 1" in outcome.detail


def test_an_id_returned_twice_keeps_the_first_answer_and_counts_the_duplicate(tmp_path):
    ews = Ews(extra_items=[vitem(pid(1), "99")])                                                   # a second, different answer for the same id
    job, _c, sink = make(tmp_path, ews, n=1)
    outcome = run(job, sink)
    assert [r["value"] for r in records(sink)] == [20.5] and "'duplicate_id': 1" in outcome.detail


def test_a_clean_read_reports_no_problems_at_all_not_even_zero_counts():
    ews = Ews()
    client = ZeepEwsClient(EboConfig("https://ebo.example", "u", "p"), invoker=ews, extra_operations=frozenset({"GetValues"}))
    read = read_values(client, tuple(pid(i) for i in range(1, 8)))
    assert len(read.readings) == 7 and read.requests == 3 and read.answered == 3
    assert dict(read.failed) == {} and dict(read.id_errors) == {}                                  # an empty tally, with no zero-valued keys


def test_a_request_that_times_out_loses_only_its_own_ids(tmp_path):
    from connectors.ebo_ews.client import EwsTimeout
    ews = Ews(steps=[EwsTimeout("request timed out")])                                           # the first (five-id) request
    job, _c, sink = make(tmp_path, ews)
    outcome = run(job, sink)
    assert len(records(sink)) == 2 and "'request_timeout': 5" in outcome.detail and outcome.complete is False


def test_an_endpoint_that_never_answers_stops_after_three_failed_requests_and_raises_timeout(tmp_path):
    ews = Ews(steps=[TimeoutError()] * 10)
    job, connector, sink = make(tmp_path, ews, n=9)                                              # five-id request plus four singles
    with pytest.raises(ConnectorFailure) as raised:
        run(job, sink)
    assert raised.value.category is ErrorCategory.TIMEOUT and raised.value.retryable is True
    assert len(ews.requests) == 3 and sink.batches == []                                         # not one timeout per remaining request


@pytest.mark.parametrize("fault,category", [(HttpStatusError(500), ErrorCategory.CONNECTION), (OSError("refused"), ErrorCategory.CONNECTION),
                                            (None, ErrorCategory.PROTOCOL)])
def test_total_failures_are_classified(tmp_path, fault, category):
    if fault is None:                                                                            # a response that does not have the verified shape
        class Garbled(Ews):
            def __call__(self, operation, payload):
                if operation == "GetWebServiceInformation":
                    return super().__call__(operation, payload)
                self.requests.append(tuple(payload["ops_request"].ids))
                return {"GetValuesItems": {"ValueItem": [{"State": 0, "Value": "1"}]}}               # an item with no Id
        ews = Garbled()
    else:
        ews = Ews(steps=[fault] * 10)
    job, _c, sink = make(tmp_path, ews, n=2)
    with pytest.raises(ConnectorFailure) as raised:
        run(job, sink)
    assert raised.value.category is category and sink.batches == []


def test_an_authentication_failure_stops_at_once_and_keeps_the_breaker_open(tmp_path):
    ews = Ews(steps=[HttpStatusError(401)])
    job, connector, sink = make(tmp_path, ews)
    with pytest.raises(ConnectorFailure) as raised:
        run(job, sink)
    assert raised.value.category is ErrorCategory.AUTHENTICATION and raised.value.retryable is False
    assert len(ews.requests) == 1 and connector.tripped is True
    with pytest.raises(ConnectorFailure) as again:
        run(job, sink)
    assert again.value.category is ErrorCategory.AUTHENTICATION and len(ews.requests) == 1       # no further request after a rejected login


def test_cancellation_stops_between_requests_and_says_what_was_not_read(tmp_path):
    ews = Ews()
    job, _c, sink = make(tmp_path, ews)
    state = {"n": 0}

    def cancelled():
        state["n"] += 1
        return state["n"] > 1                                                                    # allow the first request, cancel before the second
    outcome = run(job, sink, cancelled)
    assert len(ews.requests) == 1 and len(records(sink)) == 5 and "'not_attempted_cancelled': 2" in outcome.detail and outcome.complete is False


def test_pacing_pauses_between_requests_only(tmp_path):
    pauses = []
    ews = Ews()
    job, _c, sink = make(tmp_path, ews, sleep=pauses.append, request_delay=0.5)
    run(job, sink)
    assert len(ews.requests) == 3 and pauses == [0.5, 0.5]


def test_the_read_helper_rejects_bad_id_lists_and_clients_that_cannot_read():
    ews_client = ZeepEwsClient(EboConfig("https://ebo.example", "u", "p"), invoker=Ews(), extra_operations=frozenset({"GetValues"}))
    for bad in ((), (pid(1), pid(1)), ("",), tuple(pid(i) for i in range(MAX_POINTS + 1))):
        with pytest.raises(ConnectorFailure) as raised:
            read_values(ews_client, bad)
        assert raised.value.category is ErrorCategory.UNCLASSIFIED
    with pytest.raises(ConnectorFailure) as raised:
        read_values(object(), (pid(1),))
    assert raised.value.category is ErrorCategory.UNSUPPORTED_CAPABILITY
    unenabled = ZeepEwsClient(EboConfig("https://ebo.example", "u", "p"), invoker=Ews())            # GetValues NOT enabled
    with pytest.raises(ConnectorFailure) as raised:
        read_values(unenabled, (pid(1),))
    assert raised.value.category is ErrorCategory.UNSUPPORTED_CAPABILITY


# ================================================================================================================ delivery to Core
def test_core_rejecting_a_record_makes_the_run_fail_loudly(tmp_path):
    job, _c, _sink = make(tmp_path, Ews())
    with pytest.raises(ConnectorError) as raised:
        run(job, Sink(rejected=1))
    assert raised.value.category is ErrorCategory.CORE_REJECTED


def test_a_core_outage_propagates_and_no_core_connection_is_a_configuration_error(tmp_path):
    job, _c, _sink = make(tmp_path, Ews())

    class Down:
        def submit(self, batch):
            raise ConnectorFailure(ErrorCategory.CONNECTION, "Core ingestion request failed")
    with pytest.raises(ConnectorFailure) as raised:
        run(job, Down())
    assert raised.value.category is ErrorCategory.CONNECTION
    with pytest.raises(ConnectorError, match="no Core connection"):
        run(job, None)


# ================================================================================================================ secrets
def test_the_password_never_appears_in_failures_outcomes_batches_or_logs(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    leaky = Ews(steps=[RuntimeError(f"auth https://svc:{PASSWORD}@ebo.example Digest response={PASSWORD}")] * 10)
    job, connector, sink = make(tmp_path, leaky, n=2)
    with pytest.raises(ConnectorFailure) as raised:
        run(job, sink)
    text = str(raised.value) + repr(raised.value.diagnostics) + repr(connector) + repr(job) + "\n".join(r.getMessage() for r in caplog.records)
    ok_job, _c, ok_sink = make(tmp_path, Ews(), n=2, )
    outcome = run(ok_job, ok_sink)
    text += outcome.detail + json.dumps(ok_sink.batches)
    assert PASSWORD not in text


# ================================================================================================================ through the real runtime
@pytest.fixture
def world(tmp_path):
    FakeCore.batches, FakeCore.mode, FakeCore.auth = [], "ok", []
    core, url = serve(FakeCore)
    ews = Ews()
    registry = ConnectorRegistry()
    registry.register(registration(client_factory=lambda c: ZeepEwsClient(c, invoker=ews, extra_operations=frozenset({"GetValues"}))))
    engine = RuntimeEngine(registry, InMemorySecretStore({"ebo-pass": PASSWORD}), HttpCoreSink(url, CORE_KEY), clock=lambda: NOW)

    def add(instance_id, path, **extra):
        return engine.add_instance(InstanceConfig(instance_id, "anzma.ebo-ews", settings_for(path, **extra), {"password": "ebo-pass"}, 60.0))
    engine.ews, engine.add = ews, add
    yield engine
    engine.shutdown()
    core.shutdown()
    core.server_close()


def test_a_scheduled_run_delivers_through_the_shared_runtime_and_sink(world, tmp_path):
    world.add("ebo-1", write_mapping(tmp_path, mapping_doc(7)))
    world.start("ebo-1")
    assert world.status("ebo-1")["mode"] == "sync"
    result = [f.result(timeout=20) for f in world.tick(NOW)][0]
    assert result["ok"] is True and result["complete"] is True
    assert len(FakeCore.batches) == 1 and check_ingest_batch(FakeCore.batches[0]) == [] and set(FakeCore.auth) == {"Bearer " + CORE_KEY}
    assert len(FakeCore.batches[0]["records"]) == 7 and PASSWORD not in json.dumps(world.statuses(), default=str)


def test_lab_shaped_responses_reach_the_runtime_as_an_honest_incomplete_run_with_nothing_sent(world, tmp_path):
    world.ews.per_id = {pid(i): ("ok", "0", 0, None) for i in range(1, 8)}
    world.add("ebo-1", write_mapping(tmp_path, mapping_doc(7)))
    world.start("ebo-1")
    result = [f.result(timeout=20) for f in world.tick(NOW)][0]
    assert result["ok"] is True and result["complete"] is False and FakeCore.batches == []


def test_an_unapproved_mapping_fails_the_instance_before_any_ebo_request(world, tmp_path):
    world.add("ebo-1", write_mapping(tmp_path, mapping_doc(7), approved=False))
    with pytest.raises(Exception):
        world.start("ebo-1")
    assert world.status("ebo-1")["state"] == "FAILED" and world.ews.operations.count("GetValues") == 0 and FakeCore.batches == []


def test_an_instance_without_sync_settings_is_monitored_and_sends_nothing(world):
    world.add_instance(InstanceConfig("ebo-mon", "anzma.ebo-ews", {"base_url": "https://ebo.example", "user": "svc"}, {"password": "ebo-pass"}, 60.0))
    world.start("ebo-mon")
    assert world.status("ebo-mon")["mode"] == "health"                                              # monitored: connection test and health only
    assert [f.result(timeout=20)["detail"] for f in world.tick(NOW)] == [None] and FakeCore.batches == []
    assert "GetValues" not in world.ews.operations and world.ews.requests == []


def test_the_manifest_and_descriptor_still_claim_no_operational_capability():
    reg = registration()
    assert list(reg.manifest.capabilities) == ["discovery.assets"] and reg.descriptor.timestamps.source == "unknown" and reg.descriptor.quality.source == "unknown"
    assert not hasattr(EboEwsConnector, "read_current") and not hasattr(EboEwsConnector, "read_telemetry")
