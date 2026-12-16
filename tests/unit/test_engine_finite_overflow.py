"""Shared engine ``finite()``: an int too large for a float must be "not a finite number", never an exception.

Regression for a poison value: ``math.isfinite(10**400)`` raises OverflowError, which stopped a whole instance (UNCLASSIFIED, circuit open).
Offline only: no real device, broker or Core. The BACnet case uses the in-process simulator and a synthetic test mapping.
"""
import math
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from connectors.bacnet_ip import constants as k
from connectors.bacnet_ip.codec import ObjectId
from connectors.bacnet_ip.simulator import SimObject
from connectors.engine.telemetry import SourceReading, normalize_readings
from connectors.engine.units import finite
from tests.fixtures.runtime_stubs import T0
from tests.unit.test_bacnet_runtime_flow import FakeCore, by_asset, mapping_doc, point, run, world  # noqa: F401  (world is a fixture)

FLOAT_MAX_INT = int(1.7976931348623157e308)
NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


@pytest.mark.parametrize("value,expected", [
    (0, True), (1, True), (-1, True), (2 ** 53, True), (2 ** 53 + 1, True), (10 ** 308, True), (-(10 ** 308), True),
    (FLOAT_MAX_INT, True), (FLOAT_MAX_INT + 1, True),                      # rounds to the largest float: still convertible, so still finite
    (1.5, True), (-0.0, True), (1.7976931348623157e308, True), (5e-324, True),
    (2 ** 1024 - 1, False), (2 ** 1024, False), (-(2 ** 1024), False), (10 ** 400, False), (-(10 ** 400), False), (2 ** 5000, False),
    (float("inf"), False), (float("-inf"), False), (float("nan"), False),
    (True, False), (False, False), ("1", False), (None, False), ([1], False), (b"1", False),
], ids=lambda v: (repr(v) if len(repr(v)) < 24 else f"{type(v).__name__}~{len(repr(v))}digits"))
def test_finite_boundaries(value, expected):
    assert finite(value) is expected


def test_finite_never_raises_for_any_int_size():
    for bits in (1, 52, 53, 63, 64, 1023, 1024, 1025, 4096, 20000):
        assert finite(1 << bits) is (bits < 1024)


def test_finite_agrees_with_float_conversion_for_every_int_it_accepts():
    """The threshold is exactly ``float(x)``'s: anything finite() accepts converts, anything it refuses cannot."""
    for value in (FLOAT_MAX_INT, FLOAT_MAX_INT + 1, 2 ** 1024 - 1, 10 ** 308, 10 ** 309):
        if finite(value):
            assert math.isfinite(float(value))
        else:
            with pytest.raises(OverflowError):
                float(value)


def _mapping(points=("p",)):
    pm = SimpleNamespace(asset_external_id="a", metric_code="temperature", unit="C", source_unit="C", conversion="identity_C",
                         quality_rules={"ok": "GOOD"}, convert=lambda v: v)
    return SimpleNamespace(point=lambda i: pm if i in points else None, origin="lab_restored_backup", digest="sha256:x")


def test_normalize_readings_drops_and_counts_a_huge_int_and_keeps_the_rest():
    result = normalize_readings([SourceReading("p", 10 ** 400, "ok", NOW), SourceReading("p", 2 ** 1024, "ok", NOW),
                                 SourceReading("p", 21.5, "ok", NOW)], _mapping(), retrieved_at=NOW)
    assert dict(result.dropped) == {"value_not_numeric": 2} and result.read == 3
    assert [r["value"] for r in result.records] == [21.5]


def test_a_conversion_result_that_overflows_is_still_dropped_not_raised():
    pm = SimpleNamespace(asset_external_id="a", metric_code="temperature", unit="C", source_unit="degF", conversion="x",
                         quality_rules={"ok": "GOOD"}, convert=lambda v: v * 1e308 * 10)        # float arithmetic gives inf, not an exception
    mapping = SimpleNamespace(point=lambda i: pm, origin="lab_restored_backup", digest="sha256:x")
    result = normalize_readings([SourceReading("p", 5.0, "ok", NOW)], mapping, retrieved_at=NOW)
    assert dict(result.dropped) == {"value_not_numeric": 1} and result.records == []


# ---------------------------------------------------------------------------- BACnet: a hostile device through the real path
def test_a_bacnet_device_reporting_an_enormous_unsigned_cannot_stop_the_instance(world):  # noqa: F811
    """A multi-state present-value is an unsigned of any length up to the PDU size. 2**1500 is 188 bytes, within one datagram."""
    world.sim.devices[1001].objects.append(SimObject(ObjectId(k.MULTI_STATE_INPUT, 9), "Huge", 2 ** 1500))
    pts = [point("bacnet:1001/analog-input/1", "ahu-1", "temperature", "C", "identity_C"),
           point("bacnet:1001/multi-state-input/9", "ahu-huge", "temperature", "C", "identity_C")]
    world.add("bac-ahu", [1001], world.write("m.json", mapping_doc("bac-ahu", pts)))
    world.start("bac-ahu")
    from datetime import timedelta
    for n in range(2):                                                     # and again on the next poll
        result = run(world, T0 + timedelta(seconds=60 * n))[0]
        assert result["ok"] is True, result
        assert "'value_not_numeric': 1" in result["detail"]
        assert world.status("bac-ahu")["state"] == "RUNNING" and world.status("bac-ahu")["last_error"] is None
    assert len(FakeCore.batches) == 2 and all(set(by_asset([b])) == {"ahu-1"} for b in FakeCore.batches)
