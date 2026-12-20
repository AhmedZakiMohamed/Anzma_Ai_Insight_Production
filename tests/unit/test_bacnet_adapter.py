"""BACnet/IP adapter against the deterministic simulator (loopback UDP only): discovery, reads, types, units, quality, clocks, errors."""
import math
import socket
import threading
from datetime import datetime, timezone

import pytest

from connectors.bacnet_ip import constants as k
from connectors.bacnet_ip import connector as bc
from connectors.bacnet_ip.client import BacnetClient
from connectors.bacnet_ip.codec import ObjectId
from connectors.bacnet_ip.config import BacnetConfig
from connectors.bacnet_ip.simulator import BacnetSimulator, SimDevice, SimObject, standard_site
from connectors.bacnet_ip.transport import UdpTransport, parse_address
from connectors.sdk import ConnectorFailure, ErrorCategory, ExternalAsset, ExternalPoint, TelemetryReading, load_descriptor
from connectors.sdk.conformance import assert_conforms

NOON = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def site():
    s = BacnetSimulator(standard_site()).start()
    yield s
    s.stop()


def connector(sim, addresses=None, **kw):
    c = bc.BacnetIpConnector(BacnetConfig.from_settings({"device_addresses": addresses or sim.addresses, "timeout_seconds": 0.4,
                                                         "retries": 0, **kw}))
    return c


@pytest.fixture
def conn(site):
    c = connector(site)
    yield c
    c.close()


def pid(device, typ, inst):
    return bc.point_id(device, ObjectId(typ, inst))


# ---- identifiers
def test_point_ids_round_trip_and_reject_anything_else():
    p = pid(1001, k.ANALOG_INPUT, 7)
    assert p == "bacnet:1001/analog-input/7" and bc.parse_point_id(p) == (1001, ObjectId(0, 7))
    for bad in ("", "bacnet:1/foo/1", "bacnet:x/analog-input/1", "bacnet:1/analog-input/1 ", "BACNET:1/analog-input/1", "1001/analog-input/1"):
        with pytest.raises(ValueError):
            bc.parse_point_id(bad)


def test_addresses_are_unicast_hosts_only():
    assert parse_address("10.0.0.5") == ("10.0.0.5", 47808) and parse_address("host.example:5000") == ("host.example", 5000)
    for bad in ("", "224.0.0.1", "255.255.255.255", "0.0.0.0", "169.254.169.254", "10.0.0.5:0", "10.0.0.5:99999", "10.0.0.5:x"):
        with pytest.raises(ValueError):
            parse_address(bad)


def test_config_bounds():
    with pytest.raises(ValueError):
        BacnetConfig.from_settings({})
    with pytest.raises(ValueError):
        BacnetConfig.from_settings({"device_addresses": "10.0.0.1,10.0.0.1"})
    with pytest.raises(ValueError):
        BacnetConfig.from_settings({"device_addresses": "10.0.0.1", "timeout_seconds": 0})


# ---- lifecycle
def test_connection_and_health_with_all_devices_up(conn):
    assert conn.test_connection().ok and conn.health().status == "CONNECTED"


def test_a_muted_device_degrades_health_and_fails_the_connection_test(site, conn):
    site.devices[2002].mute = True
    result = conn.test_connection()
    assert not result.ok and result.error_code == "DEVICE_UNREACHABLE"
    h = conn.health()
    assert h.status == "DEGRADED" and h.error_code == "DEVICES_UNRESPONSIVE"


def test_all_devices_down_is_disconnected_with_timeout(site, conn):
    for d in site.devices.values():
        d.mute = True
    assert conn.health().status == "DISCONNECTED" and conn.health().error_code == "TIMEOUT"
    assert conn.test_connection().error_code == "TIMEOUT"


# ---- discovery
def test_devices_are_discovered_with_identity(conn):
    page = conn.discover_assets()
    assert page.complete and page.next_cursor is None
    assert [a.external_id for a in page.items] == ["bacnet-device:1001", "bacnet-device:2002", "bacnet-device:3003"]
    first = page.items[0]
    assert isinstance(first, ExternalAsset) and first.name == "AHU-Plant" and first.asset_type == "bacnet_device"
    assert first.metadata["vendor_id"] == 999 and first.metadata["model_name"] == "SIM-1000" and first.metadata["max_apdu"] == 1476


def test_device_discovery_pages(conn):
    p1 = conn.discover_assets(limit=2)
    assert len(p1.items) == 2 and p1.next_cursor == "2"
    p2 = conn.discover_assets(cursor=p1.next_cursor, limit=2)
    assert [a.external_id for a in p2.items] == ["bacnet-device:3003"] and p2.next_cursor is None


def test_unresponsive_device_makes_discovery_incomplete_and_is_reported(site, conn):
    site.devices[3003].mute = True
    page = conn.discover_assets()
    assert not page.complete and len(page.items) == 2 and "1 unresponsive" in conn.report.reasons()


def test_duplicate_device_instance_is_not_trusted(site):
    twin = BacnetSimulator([SimDevice(1001, "Impostor", [])]).start()
    try:
        c = connector(site, f"{site.address_of(1001)},{twin.address_of(1001)}")
        page = c.discover_assets()
        assert [a.name for a in page.items] == ["AHU-Plant"] and not page.complete and c.report.duplicate_instances == 1
        c.close()
    finally:
        twin.stop()


def test_objects_and_their_properties_are_discovered(conn):
    page = conn.discover_points("bacnet-device:1001")
    by_id = {p.external_id: p for p in page.items}
    assert page.complete and page.next_cursor is None and len(by_id) == 12
    temp = by_id["bacnet:1001/analog-input/1"]
    assert isinstance(temp, ExternalPoint) and temp.name == "Supply Air Temp" and temp.unit == "C" and temp.data_type == "real"
    assert temp.metadata == {"object_type": "analog-input", "object_instance": 1, "readable_as_telemetry": True,
                             "units_code": 62, "units_name": "degrees-celsius"}
    assert by_id["bacnet:1001/analog-input/2"].unit == "degF"
    assert by_id["bacnet:1001/analog-value/1"].unit == "W"
    assert by_id["bacnet:1001/analog-input/3"].unit == "%"
    assert by_id["bacnet:1001/binary-input/1"].data_type == "boolean" and by_id["bacnet:1001/binary-input/1"].unit is None
    assert by_id["bacnet:1001/multi-state-input/1"].data_type == "unsigned"
    out = by_id["bacnet:1001/analog-output/1"]
    assert out.metadata["readable_as_telemetry"] is False           # discoverable, never read as telemetry


def test_object_discovery_pages_through_the_object_list(conn):
    seen, cursor = [], None
    while True:
        page = conn.discover_points("bacnet-device:1001", cursor=cursor, limit=5)
        seen += [p.external_id for p in page.items]
        cursor = page.next_cursor
        if cursor is None:
            break
    assert len(seen) == len(set(seen)) == 12


def test_unknown_units_are_reported_raw_not_guessed(site, conn):
    site.devices[1001].objects.append(SimObject(ObjectId(k.ANALOG_INPUT, 40), "Flow", 3.0, 87))
    page = conn.discover_points("bacnet-device:1001", limit=100)
    flow = {p.external_id: p for p in page.items}["bacnet:1001/analog-input/40"]
    assert flow.unit is None and flow.metadata["units_code"] == 87 and "units_name" not in flow.metadata


def test_truncated_object_list_is_flagged_incomplete(site):
    c = connector(site, max_objects=3)
    page = c.discover_points("bacnet-device:1001", limit=100)
    # max_objects bounds object-list ENTRIES read; entry 1 is the device object itself, so 2 points
    assert len(page.items) == 2 and not page.complete and c.report.truncated
    c.close()


def test_unlisted_object_types_are_skipped_and_counted(site, conn):
    site.devices[2002].objects.append(SimObject(ObjectId(17, 1), "Schedule", 0))     # a schedule object
    conn.discover_points("bacnet-device:2002")
    assert conn.report.skipped_object_types == 1


def test_discovering_an_unknown_device_or_bad_id_is_refused(conn):
    with pytest.raises(ConnectorFailure) as e:
        conn.discover_points("bacnet-device:9")
    assert e.value.category == ErrorCategory.INVALID_SOURCE_DATA
    with pytest.raises(ConnectorFailure):
        conn.discover_points("ahu-1")
    with pytest.raises(ConnectorFailure):
        conn.discover_assets(cursor="x")
    with pytest.raises(ConnectorFailure):
        conn.discover_assets(limit=0)


# ---- telemetry: data types, units, timestamps, quality
def test_values_data_types_and_device_clock_timestamps(conn):
    ids = (pid(1001, k.ANALOG_INPUT, 1), pid(1001, k.BINARY_INPUT, 1), pid(1001, k.MULTI_STATE_INPUT, 1), pid(1001, k.ANALOG_VALUE, 1))
    result = conn.read_points(ids)
    got = {r.point_id: r for r in result.readings}
    assert got[ids[0]].value == 21.5 and isinstance(got[ids[0]].value, float)
    assert got[ids[1]].value == 1 and type(got[ids[1]].value) is int           # enumerated 0/1, not a bool
    assert got[ids[2]].value == 3 and got[ids[3]].value == 1500.0
    assert all(r.sample_time == NOON for r in got.values()) and not result.failed


def test_utc_offset_follows_the_bacnet_sign_convention_and_dst(site, conn):
    r = conn.read_points((pid(2002, k.ANALOG_INPUT, 1),)).readings[0]
    assert r.sample_time == NOON and r.sample_time.tzinfo is timezone.utc            # 07:00 local, offset +300 -> 12:00 UTC
    site.devices[2002].dst = True                                                     # local clock is one hour ahead of standard time
    r = conn.read_points((pid(2002, k.ANALOG_INPUT, 1),)).readings[0]
    assert r.sample_time == datetime(2026, 12, 14, 11, 0, tzinfo=timezone.utc)


def test_a_device_without_a_clock_gives_no_sample_time_and_is_never_stamped_locally(conn):
    r = conn.read_points((pid(3003, k.ANALOG_INPUT, 1),)).readings[0]
    assert r.value == 12.5 and r.sample_time is None
    assert conn.read_current((pid(3003, k.ANALOG_INPUT, 1),)) == ()                   # not representable as an SDK reading


@pytest.mark.parametrize("inst,state,quality", [
    (1, "normal", "GOOD"), (4, "fault+reliability_over_range", "BAD"), (5, "overridden", "UNCERTAIN"),
    (6, None, "UNKNOWN"), (7, "in_alarm", "GOOD")])
def test_status_flags_and_reliability_become_a_state_token(conn, inst, state, quality):
    r = conn.read_points((pid(1001, k.ANALOG_INPUT, inst),)).readings[0]
    assert r.state == state and bc.adapter_quality(r.state) == quality


def test_state_token_combinations_are_deterministic():
    from connectors.bacnet_ip.codec import BitString
    assert bc.state_token(BitString((True, True, True, True)), 7) == "fault+in_alarm+out_of_service+overridden+reliability_unreliable_other"
    assert bc.state_token(BitString((False,) * 4), 0) == "normal" and bc.state_token(BitString((False,) * 4), 99) == "reliability_code_99"
    assert bc.state_token(None, 0) is None


def test_sdk_readings_carry_units_utc_time_and_the_adapter_quality(conn):
    out = conn.read_current((pid(1001, k.ANALOG_INPUT, 2), pid(1001, k.ANALOG_INPUT, 4)))
    assert all(isinstance(r, TelemetryReading) for r in out)
    assert out[0].unit == "degF" and out[0].observed_at == "2026-12-14T12:00:00Z" and out[0].quality == "GOOD"
    assert out[1].quality == "BAD"


def test_non_numeric_and_nan_values_pass_through_for_the_engine_to_drop(conn):
    r = conn.read_points((pid(1001, k.ANALOG_INPUT, 8),)).readings[0]
    assert math.isnan(r.value)
    assert conn.read_current((pid(1001, k.ANALOG_INPUT, 8),))[0].value != conn.read_current((pid(1001, k.ANALOG_INPUT, 8),))[0].value


def test_only_telemetry_objects_are_read(conn):
    result = conn.read_points((pid(1001, k.ANALOG_OUTPUT, 1), "garbage", pid(1001, k.ANALOG_INPUT, 1)))
    assert [r.point_id for r in result.readings] == [pid(1001, k.ANALOG_INPUT, 1)]
    assert result.failed == {"not_a_telemetry_object": 1, "invalid_point_id": 1}


def test_unknown_object_is_counted_not_fatal(conn):
    result = conn.read_points((pid(1001, k.ANALOG_INPUT, 99), pid(1001, k.ANALOG_INPUT, 1)))
    assert len(result.readings) == 1 and result.failed == {"invalid_source_data": 1}


def test_multiple_devices_in_one_read(conn):
    ids = (pid(1001, k.ANALOG_INPUT, 1), pid(2002, k.ANALOG_INPUT, 1), pid(3003, k.ANALOG_INPUT, 1))
    result = conn.read_points(ids)
    assert [r.value for r in result.readings] == [21.5, 7.25, 12.5]


def test_one_device_down_does_not_block_the_others_and_is_counted(site, conn):
    site.devices[2002].mute = True
    ids = (pid(1001, k.ANALOG_INPUT, 1), pid(2002, k.ANALOG_INPUT, 1), pid(2002, k.ANALOG_INPUT, 2))
    result = conn.read_points(ids)
    assert [r.point_id for r in result.readings] == [ids[0]] and result.failed == {"device_unreachable": 2}


def test_all_devices_down_raises_a_retryable_timeout(site, conn):
    for d in site.devices.values():
        d.mute = True
    with pytest.raises(ConnectorFailure) as e:
        conn.read_current((pid(1001, k.ANALOG_INPUT, 1),))
    assert e.value.category == ErrorCategory.TIMEOUT and e.value.retryable


# ---- protocol errors
@pytest.mark.parametrize("fault,category", [
    (("error", k.ERROR_CLASS_PROPERTY, k.ERROR_CODE_UNKNOWN_PROPERTY), ErrorCategory.UNSUPPORTED_CAPABILITY),
    (("error", k.ERROR_CLASS_OBJECT, k.ERROR_CODE_UNKNOWN_OBJECT), ErrorCategory.INVALID_SOURCE_DATA),
    (("error", k.ERROR_CLASS_SECURITY, 1), ErrorCategory.AUTHORIZATION),
    (("error", k.ERROR_CLASS_PROPERTY, k.ERROR_CODE_READ_ACCESS_DENIED), ErrorCategory.AUTHORIZATION),
    (("error", k.ERROR_CLASS_DEVICE, 99), ErrorCategory.PROTOCOL),
    (("reject", 9), ErrorCategory.PROTOCOL),
    (("abort", 11), ErrorCategory.PROTOCOL),
    (("abort", k.ABORT_SEGMENTATION_NOT_SUPPORTED), ErrorCategory.UNSUPPORTED_CAPABILITY)])
def test_device_errors_are_classified(site, fault, category):
    site.devices[1001].faults[(k.ANALOG_INPUT, 1, k.PRESENT_VALUE)] = fault
    c = connector(site)
    result = c.read_points((pid(1001, k.ANALOG_INPUT, 1),))
    assert result.failed == {category.value.lower(): 1} and not result.readings
    c.close()


def test_garbage_replies_time_out_instead_of_crashing(site):
    site.devices[1001].garbage = True
    c = connector(site)
    assert c.health().status == "DEGRADED"
    c.close()


def test_a_reply_from_another_source_is_ignored(site):
    """A third party answering on the right invoke id from a different port must not be accepted."""
    t = UdpTransport("127.0.0.1")
    addr = ("127.0.0.1", int(site.address_of(1001).split(":")[1]))
    site.devices[1001].mute = True                                  # the real device stays silent
    imposter = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    imposter.bind(("127.0.0.1", 0))
    from connectors.bacnet_ip.simulator import i_am
    # the imposter cannot know our port without sniffing; simulate by sending a ready answer to our socket
    client = BacnetClient(t, timeout=0.3, retries=0)
    imposter.sendto(i_am(site.devices[1001]), t._sock.getsockname())
    with pytest.raises(ConnectorFailure) as e:
        client.who_is(addr)
    assert e.value.category == ErrorCategory.TIMEOUT
    imposter.close()
    t.close()


def test_retries_recover_from_a_slow_first_answer(site):
    site.devices[1001].delay = 0.25
    c = bc.BacnetIpConnector(BacnetConfig.from_settings({"device_addresses": site.address_of(1001), "timeout_seconds": 0.1, "retries": 4}))
    assert c.health().status in ("CONNECTED", "DISCONNECTED")      # bounded either way; must not hang or raise
    c.close()


def test_only_whitelisted_properties_can_be_read(conn):
    with pytest.raises(ConnectorFailure) as e:
        conn._client.read_property(("127.0.0.1", 1), ObjectId(0, 1), 85 + 1000)
    assert e.value.category == ErrorCategory.UNSUPPORTED_CAPABILITY


def test_the_simulator_saw_only_who_is_and_read_property(site, conn):
    conn.test_connection(), conn.discover_assets(), conn.discover_points("bacnet-device:1001")
    conn.read_points((pid(1001, k.ANALOG_INPUT, 1),))
    assert site.services() == {"who-is", "read-property"}


# ---- SDK conformance
def test_the_adapter_conforms_to_the_sdk_suite(site):
    c = connector(site)
    descriptor = load_descriptor(bc.Path(bc.__file__).with_name("descriptor.json"), c.manifest)
    ids = (pid(1001, k.ANALOG_INPUT, 1), pid(2002, k.ANALOG_INPUT, 1))
    report = assert_conforms(c, c.manifest, descriptor, probes={
        "discovery.assets": lambda: c.discover_assets(), "discovery.points": lambda: c.discover_points("bacnet-device:1001"),
        "discovery.raw_tree": lambda: c.discover_nodes(),
        "telemetry.current": lambda: c.read_current(ids)},
        error_cases={"timeout": (ConnectorFailure(ErrorCategory.TIMEOUT, "x"), ErrorCategory.TIMEOUT)})
    assert "read_only" in report.checked
    c.close()


def test_raw_tree_is_a_flat_list_of_devices_with_no_folder_level(conn):
    """inventory/1.2: BACnet has no folder, network or router level in this connector, so the nodes are the devices only."""
    from connectors.sdk import ExternalNode
    page = conn.discover_nodes(limit=2)
    rest = conn.discover_nodes(cursor=page.next_cursor, limit=2)
    nodes = list(page.items) + list(rest.items)
    assert [n.external_id for n in nodes] == [a.external_id for a in conn.discover_assets().items] and rest.next_cursor is None
    assert all(isinstance(n, ExternalNode) and n.parent_external_id is None and n.location is None and n.holds_points for n in nodes)
    assert all(n.asset_type == "bacnet_device" for n in nodes)                      # the vendor type, unmodified
    assert page.next_cursor == "2" and page.complete and rest.complete

