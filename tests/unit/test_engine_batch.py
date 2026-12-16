"""The shared engine batch envelope, timestamp helpers and retry arithmetic, and that both adapters use them."""
from datetime import datetime, timedelta, timezone

import pytest

from connectors.engine import batch, records, retry
from connectors.reference_rest import connector as ref


def test_envelope_has_exactly_the_ingest_1_0_keys_in_order():
    env = batch.envelope(batch_id="b", sent_at="2026-01-01T00:00:00Z", source={"source_code": "S"}, building_code="B",
                         delivery_mode="LIVE", records=(1, 2))
    assert list(env) == ["contract_version", "batch_id", "sent_at", "source", "building_code", "delivery_mode", "records"]
    assert env["contract_version"] == "1.0" and env["records"] == [1, 2]


def test_utc_z_precision_and_zone_requirements():
    zone = timezone(timedelta(hours=2))
    assert records.utc_z(datetime(2026, 1, 1, 2, 0, 0, tzinfo=zone)) == "2026-01-01T00:00:00Z"
    assert records.utc_z(datetime(2026, 1, 1, 0, 0, 0, 5, tzinfo=timezone.utc)) == "2026-01-01T00:00:00.000005Z"
    with pytest.raises(ValueError):
        records.retrieval_stamp(datetime(2026, 1, 1))


def test_retry_arithmetic():
    assert [retry.backoff_seconds(a) for a in range(5)] == [1, 2, 4, 8, 8]
    assert retry.is_retryable_http_status(429) and retry.is_retryable_http_status(503) and not retry.is_retryable_http_status(404)
    assert retry.retry_delay_seconds(0, {"Retry-After": "3"}) == 3
    assert retry.retry_delay_seconds(0, {"Retry-After": "999"}) == 8
    assert retry.retry_delay_seconds(2, {"Retry-After": "x"}) == 4 and retry.retry_delay_seconds(1, None) == 2
    assert retry.retry_delay_seconds(0, {"Retry-After": "-5"}) == 0


def test_both_adapters_use_the_engine():
    from connectors.ebo_ews import batch as ebo_batch, normalize
    from connectors.engine.errors import ConnectorError
    assert ref.ConnectorError is ConnectorError and ref.envelope is batch.envelope
    assert ebo_batch.envelope is batch.envelope and normalize.utc_z is records.utc_z


def test_event_record_has_the_ingest_1_0_shape_and_both_adapters_build_it_through_the_engine():
    rec = records.event_record(source_event_id="e", asset_external_id="A", event_type="t", observed_at="2026-01-01T00:00:00Z",
                               severity="INFO", details={}, source_metadata={"k": 1})
    assert list(rec) == ["record_type", "source_event_id", "asset", "event_type", "observed_at", "severity", "details",
                         "source_metadata"]
    assert rec["record_type"] == "event" and rec["asset"] == {"external_id": "A"}
    from connectors.ebo_ews import normalize
    assert ref.event_record is records.event_record and normalize.event_record is records.event_record
