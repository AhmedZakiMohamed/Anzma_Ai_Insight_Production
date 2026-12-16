"""BACnet/IP wire codec (BVLC + NPDU + APDU), reduced to what a READ-ONLY adapter needs.

Encoders exist ONLY for Who-Is and ReadProperty; there is no encoder for any write, command, acknowledgement, subscription or
reinitialisation service, so such a message cannot be built from this package. Decoders are strict and bounded: any malformed input
raises ``BacnetDecodeError`` (never an index error, never a partial value). Values decode to plain Python types.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass
from datetime import date, time
from typing import Any

BVLC_TYPE = 0x81
BVLC_UNICAST, BVLC_BROADCAST = 0x0A, 0x0B
MAX_PDU = 1476
MAX_DEPTH = 8
MAX_VALUES = 256

PDU_CONFIRMED, PDU_UNCONFIRMED, PDU_SIMPLE_ACK, PDU_COMPLEX_ACK = 0, 1, 2, 3
PDU_SEGMENT_ACK, PDU_ERROR, PDU_REJECT, PDU_ABORT = 4, 5, 6, 7
SVC_I_AM, SVC_WHO_IS, SVC_READ_PROPERTY = 0, 8, 12


class BacnetDecodeError(ValueError):
    pass


@dataclass(frozen=True)
class ObjectId:
    type: int
    instance: int

    def __post_init__(self) -> None:
        if not 0 <= self.type < 1024 or not 0 <= self.instance < 1 << 22:
            raise ValueError("object type is 10 bits and instance is 22 bits")

    def pack(self) -> int:
        return (self.type << 22) | self.instance


@dataclass(frozen=True)
class Enumerated:
    value: int


@dataclass(frozen=True)
class BitString:
    bits: tuple[bool, ...]


@dataclass(frozen=True)
class Unsigned:
    value: int


@dataclass(frozen=True)
class IAm:
    device: ObjectId
    max_apdu: int
    segmentation: int
    vendor_id: int


@dataclass(frozen=True)
class ReadPropertyAck:
    obj: ObjectId
    prop: int
    index: int | None
    values: tuple[Any, ...]


@dataclass(frozen=True)
class DeviceError:
    kind: str              # "error" | "reject" | "abort"
    code: int
    error_class: int | None = None


# --------------------------------------------------------------------------------------------------------- encoding
def _uint_bytes(value: int) -> bytes:
    if value < 0:
        raise ValueError("unsigned value is negative")
    return value.to_bytes(max(1, (value.bit_length() + 7) // 8), "big")


def _tag(number: int, context: bool, length: int) -> bytes:
    head = (number << 4) | (0x08 if context else 0)
    if length <= 4:
        return bytes([head | length])
    if length <= 253:
        return bytes([head | 5, length])
    raise ValueError("length too large for this encoder")


def _ctx_uint(number: int, value: int) -> bytes:
    raw = _uint_bytes(value)
    return _tag(number, True, len(raw)) + raw


def _ctx_objid(number: int, obj: ObjectId) -> bytes:
    return _tag(number, True, 4) + struct.pack(">I", obj.pack())


def _bvlc(function: int, npdu_apdu: bytes) -> bytes:
    return struct.pack(">BBH", BVLC_TYPE, function, 4 + len(npdu_apdu)) + npdu_apdu


def encode_who_is(low: int | None = None, high: int | None = None, *, broadcast: bool = False) -> bytes:
    if (low is None) != (high is None):
        raise ValueError("Who-Is limits come as a pair")
    apdu = bytes([PDU_UNCONFIRMED << 4, SVC_WHO_IS])
    if low is not None:
        if not 0 <= low <= high < 1 << 22:
            raise ValueError("invalid Who-Is range")
        apdu += _ctx_uint(0, low) + _ctx_uint(1, high)
    npdu = bytes([1, 0x20, 0xFF, 0xFF, 0, 0xFF]) if broadcast else bytes([1, 0])   # global broadcast carries a destination
    return _bvlc(BVLC_BROADCAST if broadcast else BVLC_UNICAST, npdu + apdu)


def encode_read_property(invoke_id: int, obj: ObjectId, prop: int, index: int | None = None) -> bytes:
    if not 0 <= invoke_id <= 255:
        raise ValueError("invoke id is one byte")
    apdu = bytes([PDU_CONFIRMED << 4, 0x05, invoke_id, SVC_READ_PROPERTY])   # no segmentation accepted; max APDU 1476
    apdu += _ctx_objid(0, obj) + _ctx_uint(1, prop)
    if index is not None:
        apdu += _ctx_uint(2, index)
    return _bvlc(BVLC_UNICAST, bytes([1, 0x04]) + apdu)   # 0x04: data expecting reply


# --------------------------------------------------------------------------------------------------------- decoding
class _Reader:
    def __init__(self, data: bytes):
        self.data, self.pos = data, 0

    def take(self, n: int) -> bytes:
        if n < 0 or self.pos + n > len(self.data):
            raise BacnetDecodeError("truncated")
        chunk = self.data[self.pos:self.pos + n]
        self.pos += n
        return chunk

    def peek(self) -> int:
        if self.pos >= len(self.data):
            raise BacnetDecodeError("truncated")
        return self.data[self.pos]

    def done(self) -> bool:
        return self.pos >= len(self.data)


def _read_tag(r: _Reader) -> tuple[int, bool, int, bool, bool]:
    """(number, context?, length-or-value, opening?, closing?)."""
    first = r.take(1)[0]
    number, context, low = first >> 4, bool(first & 0x08), first & 0x07
    if number == 15:
        number = r.take(1)[0]
    if context and low == 6:
        return number, True, 0, True, False
    if context and low == 7:
        return number, True, 0, False, True
    if low == 5:
        low = r.take(1)[0]
        if low == 254:
            low = struct.unpack(">H", r.take(2))[0]
        elif low == 255:
            low = struct.unpack(">I", r.take(4))[0]
    return number, context, low, False, False


def _decode_application(number: int, length: int, r: _Reader) -> Any:
    if number == 1:                                         # boolean: the value is IN the tag
        return bool(length)
    body = r.take(length)
    if number == 0:
        return None
    if number == 2:
        return Unsigned(int.from_bytes(body, "big"))
    if number == 3:
        return int.from_bytes(body, "big", signed=True)
    if number == 4:
        if length != 4:
            raise BacnetDecodeError("real must be 4 bytes")
        return struct.unpack(">f", body)[0]
    if number == 5:
        if length != 8:
            raise BacnetDecodeError("double must be 8 bytes")
        return struct.unpack(">d", body)[0]
    if number == 6:
        return bytes(body)
    if number == 7:
        if not body or body[0] != 0:                        # only character set 0 (UTF-8) is accepted; others are refused, not guessed
            raise BacnetDecodeError("unsupported character set")
        try:
            return body[1:].decode("utf-8")
        except UnicodeDecodeError:
            raise BacnetDecodeError("invalid text") from None
    if number == 8:
        if not body or body[0] > 7 or (len(body) == 1 and body[0]):
            raise BacnetDecodeError("invalid bit string")
        bits = [bool(byte >> (7 - i) & 1) for byte in body[1:] for i in range(8)]
        return BitString(tuple(bits[:len(bits) - body[0]]))
    if number == 9:
        return Enumerated(int.from_bytes(body, "big"))
    if number == 10:
        if length != 4:
            raise BacnetDecodeError("date must be 4 bytes")
        y, m, d, _w = body
        if 255 in (y, m, d) or m > 12 or d > 31:
            return None                                      # unspecified / wildcard: the source did not say
        try:
            return date(1900 + y, m, d)
        except ValueError:
            raise BacnetDecodeError("invalid date") from None
    if number == 11:
        if length != 4:
            raise BacnetDecodeError("time must be 4 bytes")
        h, mi, s, hs = body
        if 255 in (h, mi, s):
            return None
        try:
            return time(h, mi, s, min(hs, 99) * 10000 if hs != 255 else 0)
        except ValueError:
            raise BacnetDecodeError("invalid time") from None
    if number == 12:
        if length != 4:
            raise BacnetDecodeError("object identifier must be 4 bytes")
        packed = struct.unpack(">I", body)[0]
        return ObjectId(packed >> 22, packed & 0x3FFFFF)
    raise BacnetDecodeError("unsupported application tag")


def _decode_values(r: _Reader, depth: int = 0) -> tuple[Any, ...]:
    """Application-tagged values up to a closing tag (not consumed) or the end of data. Constructed values are refused: a property this
    adapter reads is a primitive, and an unexpected structure must not be half-parsed."""
    out: list[Any] = []
    while not r.done():
        first = r.peek()
        if first & 0x0F == 0x0F and first & 0x08:           # closing tag
            break
        if depth >= MAX_DEPTH or len(out) >= MAX_VALUES:
            raise BacnetDecodeError("too deeply nested or too many values")
        number, context, length, opening, _closing = _read_tag(r)
        if context or opening:
            raise BacnetDecodeError("unexpected context or constructed value")
        out.append(_decode_application(number, length, r))
    return tuple(out)


def _context_uint(r: _Reader, expect: int) -> int:
    number, context, length, opening, closing = _read_tag(r)
    if not context or number != expect or opening or closing or not 1 <= length <= 4:
        raise BacnetDecodeError("unexpected tag")
    return int.from_bytes(r.take(length), "big")


def _split(datagram: bytes) -> tuple[int, bytes]:
    """(BVLC function, NPDU+APDU) after validating the BVLC header and length."""
    if not 4 <= len(datagram) <= MAX_PDU + 64:
        raise BacnetDecodeError("bad datagram size")
    typ, function, length = struct.unpack(">BBH", datagram[:4])
    if typ != BVLC_TYPE or length != len(datagram):
        raise BacnetDecodeError("bad BVLC header")
    return function, datagram[4:]


def _apdu(function: int, body: bytes) -> bytes:
    if function not in (BVLC_UNICAST, BVLC_BROADCAST):
        raise BacnetDecodeError("unsupported BVLC function")
    if len(body) < 2 or body[0] != 1:
        raise BacnetDecodeError("unsupported NPDU version")
    control, pos = body[1], 2
    if control & 0x80:
        raise BacnetDecodeError("network layer messages are not supported")
    if control & 0x20:                                      # destination specifier: DNET(2) DLEN(1) DADR(DLEN)
        if len(body) < pos + 3:
            raise BacnetDecodeError("truncated")
        pos += 3 + body[pos + 2]
    if control & 0x08:                                      # source specifier: SNET(2) SLEN(1) SADR(SLEN)
        if len(body) < pos + 3:
            raise BacnetDecodeError("truncated")
        pos += 3 + body[pos + 2]
    if control & 0x20:
        pos += 1                                            # hop count
    if pos >= len(body):
        raise BacnetDecodeError("no APDU")
    return body[pos:]


def decode_i_am(datagram: bytes) -> IAm | None:
    """The I-Am in ``datagram``, or None when it is some other (well-formed) message."""
    apdu = _apdu(*_split(datagram))
    if apdu[0] >> 4 != PDU_UNCONFIRMED or len(apdu) < 2 or apdu[1] != SVC_I_AM:
        return None
    r = _Reader(apdu[2:])
    values = []
    for _ in range(4):
        number, context, length, opening, closing = _read_tag(r)
        if context or opening or closing:
            raise BacnetDecodeError("malformed I-Am")
        values.append(_decode_application(number, length, r))
    if not r.done() or not isinstance(values[0], ObjectId) or values[0].type != 8 or not all(
            isinstance(v, Unsigned) for v in (values[1], values[3])) or not isinstance(values[2], Enumerated):
        raise BacnetDecodeError("malformed I-Am")
    return IAm(values[0], values[1].value, values[2].value, values[3].value)


def decode_response(datagram: bytes, invoke_id: int) -> ReadPropertyAck | DeviceError | None:
    """The answer to confirmed request ``invoke_id``: an ack, a device error/reject/abort, or None if it is not for this request."""
    apdu = _apdu(*_split(datagram))
    kind = apdu[0] >> 4
    if kind == PDU_COMPLEX_ACK:
        if apdu[0] & 0x0C:
            raise BacnetDecodeError("segmented response")
        if len(apdu) < 3:
            raise BacnetDecodeError("truncated")
        if apdu[1] != invoke_id:
            return None
        if apdu[2] != SVC_READ_PROPERTY:
            raise BacnetDecodeError("unexpected service in acknowledgement")
        r = _Reader(apdu[3:])
        number, context, length, _o, _c = _read_tag(r)
        if not context or number != 0 or length != 4:
            raise BacnetDecodeError("malformed ReadProperty ack")
        packed = struct.unpack(">I", r.take(4))[0]
        prop = _context_uint(r, 1)
        index = None
        if r.peek() >> 4 == 2 and r.peek() & 0x08:
            index = _context_uint(r, 2)
        number, context, _l, opening, _c = _read_tag(r)
        if not (context and number == 3 and opening):
            raise BacnetDecodeError("malformed ReadProperty ack")
        values = _decode_values(r)
        number, context, _l, _o, closing = _read_tag(r)
        if not (context and number == 3 and closing) or not r.done():
            raise BacnetDecodeError("malformed ReadProperty ack")
        return ReadPropertyAck(ObjectId(packed >> 22, packed & 0x3FFFFF), prop, index, values)
    if kind in (PDU_ERROR, PDU_REJECT, PDU_ABORT):
        if len(apdu) < 3:
            raise BacnetDecodeError("truncated")
        if apdu[1] != invoke_id:
            return None
        if kind == PDU_ERROR:
            r = _Reader(apdu[3:])
            vals = []
            for _ in range(2):
                number, context, length, _o, _c = _read_tag(r)
                if context or number != 9:
                    raise BacnetDecodeError("malformed error PDU")
                vals.append(_decode_application(number, length, r).value)
            return DeviceError("error", vals[1], vals[0])
        return DeviceError("reject" if kind == PDU_REJECT else "abort", apdu[2])
    if kind in (PDU_SIMPLE_ACK, PDU_SEGMENT_ACK):
        raise BacnetDecodeError("unexpected acknowledgement type for a read")
    return None
