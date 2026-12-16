"""BACnet/IP codec: exact bytes, round trips, hostile input. No sockets."""
import struct
from datetime import date, time

import pytest

from connectors.bacnet_ip import codec as c
from connectors.bacnet_ip import simulator as sim


def test_read_property_and_who_is_encode_to_known_bytes():
    assert c.encode_read_property(7, c.ObjectId(0, 1), 85).hex() == "810a0011" "0104" "0005070c" "0c00000001" "1955"
    assert c.encode_who_is().hex() == "810a00080100" "1008"
    assert c.encode_who_is(1, 5).hex() == "810a000c0100" "1008" "0901" "1905"
    assert c.encode_read_property(7, c.ObjectId(8, 1001), 76, 0).hex().endswith("0c020003e9" "194c" "2900")


def test_the_codec_can_encode_only_who_is_and_read_property():
    encoders = {n for n in dir(c) if n.startswith("encode_")}
    assert encoders == {"encode_who_is", "encode_read_property"}            # no write, command, subscribe, acknowledge or reinitialize
    for word in ("write", "command", "subscribe", "reinit", "acknowledge", "createobject", "deleteobject"):
        assert not any(word in n.lower() for n in dir(c)), word


@pytest.mark.parametrize("value", [21.5, 0.0, -3.25, c.Unsigned(0), c.Unsigned(70000), c.Enumerated(1), 5, -300, True, False,
                                   "héllo", c.ObjectId(2, 77), date(2026, 12, 14), time(12, 30, 15, 250000),
                                   c.BitString((True, False, False, True))])
def test_every_supported_type_round_trips(value):
    data = sim.ack(5, c.ObjectId(0, 1), 85, None, [value])
    out = c.decode_response(data, 5)
    assert isinstance(out, c.ReadPropertyAck) and out.values == (value,)


def test_ack_carries_array_index_and_several_values():
    out = c.decode_response(sim.ack(9, c.ObjectId(8, 5), 76, 3, [c.ObjectId(0, 1), c.ObjectId(0, 2)]), 9)
    assert out.index == 3 and out.values == (c.ObjectId(0, 1), c.ObjectId(0, 2)) and out.obj == c.ObjectId(8, 5)


def test_i_am_round_trip_and_other_messages_are_not_i_am():
    dev = sim.SimDevice(1234, "x")
    iam = c.decode_i_am(sim.i_am(dev))
    assert iam.device == c.ObjectId(8, 1234) and iam.vendor_id == 999 and iam.max_apdu == 1476
    assert c.decode_i_am(c.encode_who_is()) is None


def test_errors_rejects_and_aborts_decode():
    assert c.decode_response(sim.error_pdu(4, 2, 32), 4) == c.DeviceError("error", 32, 2)
    assert c.decode_response(sim.reject_pdu(4, 9), 4) == c.DeviceError("reject", 9)
    assert c.decode_response(sim.abort_pdu(4, 4), 4) == c.DeviceError("abort", 4)


def test_an_answer_for_another_invoke_id_is_ignored():
    assert c.decode_response(sim.ack(5, c.ObjectId(0, 1), 85, None, [1.0]), 6) is None
    assert c.decode_response(sim.error_pdu(5, 2, 32), 6) is None


def test_unspecified_date_and_time_decode_to_none():
    raw = b"\xa4\xff\xff\xff\xff"
    data = sim.ack(1, c.ObjectId(8, 1), 56, None, [None])
    assert c.decode_response(data, 1).values == (None,)
    r = c._Reader(raw[1:])
    assert c._decode_application(10, 4, r) is None


@pytest.mark.parametrize("make", [
    lambda: sim.ack(1, c.ObjectId(0, 1), 85, None, [1.0])[:-3],                          # truncated
    lambda: b"\x81\x0a\x00\x05\x01",                                                     # length field lies
    lambda: b"\x82" + sim.ack(1, c.ObjectId(0, 1), 85, None, [1.0])[1:],                 # not BACnet/IP
    lambda: b"",
    lambda: b"\x00" * 3,
])
def test_malformed_datagrams_raise_only_decode_errors(make):
    with pytest.raises(c.BacnetDecodeError):
        c.decode_response(make(), 1)


def test_every_prefix_and_every_single_byte_mutation_fails_cleanly():
    good = sim.ack(1, c.ObjectId(0, 1), 85, None, [21.5])
    for n in range(len(good)):
        try:
            c.decode_response(good[:n], 1)
        except c.BacnetDecodeError:
            pass
    for i in range(4, len(good)):                     # keep the BVLC header valid so the APDU decoder is the one exercised
        for b in (0x00, 0xFF, 0x7F, 0x80):
            bad = good[:i] + bytes([b]) + good[i + 1:]
            try:
                c.decode_response(bad, 1)
            except c.BacnetDecodeError:
                pass                                   # anything else (IndexError, struct.error, ...) fails the test


def test_segmented_response_and_foreign_character_sets_are_refused():
    seg = bytearray(sim.ack(1, c.ObjectId(0, 1), 85, None, [1.0]))
    seg[6] |= 0x0C                                     # segmented-message + more-follows flags in the PDU header
    with pytest.raises(c.BacnetDecodeError):
        c.decode_response(bytes(seg), 1)
    text = bytes([0x74, 4]) + "ab".encode("utf-16-be")   # character set 4 (UCS-2): refused, not guessed
    with pytest.raises(c.BacnetDecodeError):
        c._decode_application(7, 5, c._Reader(text[1:]))


def test_constructed_or_context_values_inside_a_value_are_refused():
    data = bytearray(sim.ack(1, c.ObjectId(0, 1), 85, None, [1.0]))
    # replace the application REAL tag (0x44) by a context tag 0 (0x09) of length 1
    i = data.index(0x44)
    data[i:i + 5] = bytes([0x09, 0x01, 0x00, 0x00, 0x00])
    with pytest.raises(c.BacnetDecodeError):
        c.decode_response(bytes(data), 1)


def test_object_id_limits():
    with pytest.raises(ValueError):
        c.ObjectId(1024, 0)
    with pytest.raises(ValueError):
        c.ObjectId(0, 1 << 22)
    with pytest.raises(ValueError):
        c.encode_read_property(256, c.ObjectId(0, 1), 85)
