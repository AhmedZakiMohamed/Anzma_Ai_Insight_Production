"""Deterministic BACnet/IP simulator for tests and demos. NOT used by the adapter (a contract test enforces that).

One UDP socket on loopback per virtual device. It answers only Who-Is (with I-Am) and ReadProperty; any other service is rejected
and logged, so a test can prove the adapter never sent anything else. Behaviours (mute, delay, garbage, per-property error / reject /
abort) are plain attributes set by the test. Values, flags and clocks are fixed: the same run produces the same bytes.
"""
from __future__ import annotations

import socket
import struct
import threading
import time as _time
from dataclasses import dataclass, field
from datetime import date, datetime, time
from typing import Any

from . import constants as k
from .codec import (BVLC_TYPE, BVLC_UNICAST, BitString, Enumerated, ObjectId, Unsigned, _Reader, _apdu, _context_uint, _decode_application,
                    _read_tag, _split, _tag)


# ------------------------------------------------------------------------------------------------------------ encoding
def enc(value: Any) -> bytes:
    if value is None:
        return b"\x00"
    if isinstance(value, bool):
        return bytes([0x10 | int(value)])
    if isinstance(value, Unsigned):
        raw = value.value.to_bytes(max(1, (value.value.bit_length() + 7) // 8), "big")
        return _tag(2, False, len(raw)) + raw
    if isinstance(value, Enumerated):
        raw = value.value.to_bytes(max(1, (value.value.bit_length() + 7) // 8), "big")
        return _tag(9, False, len(raw)) + raw
    if isinstance(value, int):
        raw = value.to_bytes(max(1, (value.bit_length() + 8) // 8), "big", signed=True)
        return _tag(3, False, len(raw)) + raw
    if isinstance(value, float):
        return _tag(4, False, 4) + struct.pack(">f", value)
    if isinstance(value, str):
        raw = b"\x00" + value.encode("utf-8")
        return _tag(7, False, len(raw)) + raw
    if isinstance(value, ObjectId):
        return _tag(12, False, 4) + struct.pack(">I", value.pack())
    if isinstance(value, BitString):
        bits = list(value.bits)
        pad = (-len(bits)) % 8
        bits += [False] * pad
        body = bytes([pad]) + bytes(sum(int(b) << (7 - i) for i, b in enumerate(bits[n:n + 8])) for n in range(0, len(bits), 8))
        return _tag(8, False, len(body)) + body
    if isinstance(value, date):
        return _tag(10, False, 4) + bytes([value.year - 1900, value.month, value.day, value.isoweekday()])
    if isinstance(value, time):
        return _tag(11, False, 4) + bytes([value.hour, value.minute, value.second, value.microsecond // 10000])
    raise TypeError("simulator cannot encode this value")


def _ctx(number: int, value: int) -> bytes:
    raw = value.to_bytes(max(1, (value.bit_length() + 7) // 8), "big")
    return _tag(number, True, len(raw)) + raw


def _bvlc(apdu: bytes) -> bytes:
    npdu = b"\x01\x00" + apdu
    return struct.pack(">BBH", BVLC_TYPE, BVLC_UNICAST, 4 + len(npdu)) + npdu


def i_am(device: "SimDevice") -> bytes:
    return _bvlc(bytes([0x10, 0]) + enc(ObjectId(k.DEVICE, device.instance)) + enc(Unsigned(1476)) + enc(Enumerated(3)) + enc(Unsigned(device.vendor_id)))


def ack(invoke: int, obj: ObjectId, prop: int, index: int | None, values: list[Any]) -> bytes:
    body = _tag(0, True, 4) + struct.pack(">I", obj.pack()) + _ctx(1, prop) + (_ctx(2, index) if index is not None else b"")
    return _bvlc(bytes([0x30, invoke, 12]) + body + b"\x3e" + b"".join(enc(v) for v in values) + b"\x3f")


def error_pdu(invoke: int, error_class: int, code: int) -> bytes:
    return _bvlc(bytes([0x50, invoke, 12]) + enc(Enumerated(error_class)) + enc(Enumerated(code)))


def reject_pdu(invoke: int, reason: int) -> bytes:
    return _bvlc(bytes([0x60, invoke, reason]))


def abort_pdu(invoke: int, reason: int) -> bytes:
    return _bvlc(bytes([0x71, invoke, reason]))


# ---------------------------------------------------------------------------------------------------------- model
@dataclass
class SimObject:
    obj: ObjectId
    name: str
    value: Any                              # float, int (-> Unsigned / Enumerated per type) or None
    units: int | None = None
    flags: tuple[bool, bool, bool, bool] | None = (False, False, False, False)   # None: no status-flags property
    reliability: int | None = None          # None: no reliability property
    description: str | None = None


@dataclass
class SimDevice:
    instance: int
    name: str
    objects: list[SimObject] = field(default_factory=list)
    vendor_id: int = 999
    vendor_name: str = "Anzma Simulated Controls"
    model_name: str = "SIM-1000"
    clock: datetime | None = datetime(2026, 12, 14, 12, 0, 0)   # the device's LOCAL time; None: the device has no clock
    utc_offset: int = 0                                          # minutes, BACnet sign: UTC = local standard + offset
    dst: bool = False
    # behaviours a test may set
    mute: bool = False
    garbage: bool = False
    delay: float = 0.0
    faults: dict[tuple[int, int, int], tuple] = field(default_factory=dict)   # (type, instance, property) -> ("error", cls, code) | ("reject", r) | ("abort", r)

    def find(self, obj: ObjectId) -> SimObject | None:
        return next((o for o in self.objects if o.obj == obj), None)

    def _point_value(self, o: SimObject) -> Any:
        if o.value is None:
            return None
        if o.obj.type in (k.ANALOG_INPUT, k.ANALOG_OUTPUT, k.ANALOG_VALUE):
            return float(o.value)
        if o.obj.type in (k.BINARY_INPUT, k.BINARY_OUTPUT, k.BINARY_VALUE):
            return Enumerated(int(o.value))
        return Unsigned(int(o.value))

    def read(self, obj: ObjectId, prop: int, index: int | None) -> tuple:
        """("ok", [values]) or ("error", class, code)."""
        unknown_object, unknown_prop = ("error", k.ERROR_CLASS_OBJECT, k.ERROR_CODE_UNKNOWN_OBJECT), ("error", k.ERROR_CLASS_PROPERTY, k.ERROR_CODE_UNKNOWN_PROPERTY)
        if obj == ObjectId(k.DEVICE, self.instance):
            if prop == k.OBJECT_NAME:
                return "ok", [self.name]
            if prop == k.VENDOR_NAME:
                return "ok", [self.vendor_name]
            if prop == k.MODEL_NAME:
                return "ok", [self.model_name]
            if prop == k.VENDOR_ID:
                return "ok", [Unsigned(self.vendor_id)]
            if prop == k.OBJECT_LIST:
                items = [ObjectId(k.DEVICE, self.instance)] + [o.obj for o in self.objects]
                if index is None:
                    return "abort", k.ABORT_SEGMENTATION_NOT_SUPPORTED
                if index == 0:
                    return "ok", [Unsigned(len(items))]
                return ("ok", [items[index - 1]]) if 1 <= index <= len(items) else ("error", k.ERROR_CLASS_PROPERTY, 42)
            if prop in (k.LOCAL_DATE, k.LOCAL_TIME, k.UTC_OFFSET, k.DST_STATUS):
                if self.clock is None:
                    return unknown_prop
                return "ok", [{k.LOCAL_DATE: self.clock.date(), k.LOCAL_TIME: self.clock.time(), k.UTC_OFFSET: self.utc_offset,
                               k.DST_STATUS: self.dst}[prop]]
            return unknown_prop
        o = self.find(obj)
        if o is None:
            return unknown_object
        if prop == k.OBJECT_NAME:
            return "ok", [o.name]
        if prop == k.DESCRIPTION:
            return ("ok", [o.description]) if o.description else unknown_prop
        if prop == k.PRESENT_VALUE:
            return "ok", [self._point_value(o)]
        if prop == k.STATUS_FLAGS:
            return ("ok", [BitString(o.flags)]) if o.flags is not None else unknown_prop
        if prop == k.RELIABILITY:
            return ("ok", [Enumerated(o.reliability)]) if o.reliability is not None else unknown_prop
        if prop == k.UNITS:
            return ("ok", [Enumerated(o.units)]) if o.units is not None else unknown_prop
        return unknown_prop


class BacnetSimulator:
    def __init__(self, devices: list[SimDevice]):
        self.devices = {d.instance: d for d in devices}
        self.log: list[tuple[int, str]] = []          # (device instance, service) for every datagram a device received
        self._socks: dict[int, socket.socket] = {}
        self._threads: list[threading.Thread] = []
        self._stop = threading.Event()

    def start(self) -> "BacnetSimulator":
        for instance in self.devices:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.bind(("127.0.0.1", 0))
            sock.settimeout(0.05)
            self._socks[instance] = sock
            thread = threading.Thread(target=self._serve, args=(instance, sock), daemon=True)
            thread.start()
            self._threads.append(thread)
        return self

    def stop(self) -> None:
        self._stop.set()
        for t in self._threads:
            t.join(timeout=2)
        for s in self._socks.values():
            s.close()

    def address_of(self, instance: int) -> str:
        return f"127.0.0.1:{self._socks[instance].getsockname()[1]}"

    @property
    def addresses(self) -> str:
        return ",".join(self.address_of(i) for i in sorted(self.devices))

    def services(self) -> set[str]:
        return {s for _i, s in self.log}

    # -- serving -----------------------------------------------------------------------------------------------------------------
    def _serve(self, instance: int, sock: socket.socket) -> None:
        device = self.devices[instance]
        while not self._stop.is_set():
            try:
                data, source = sock.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                return
            reply = self._handle(device, data)
            if device.mute or reply is None:
                continue
            if device.delay:
                _time.sleep(device.delay)
            sock.sendto(b"\xde\xad\xbe\xef" if device.garbage else reply, source)

    def _handle(self, device: SimDevice, data: bytes) -> bytes | None:
        try:
            apdu = _apdu(*_split(data))
        except ValueError:
            self.log.append((device.instance, "malformed"))
            return None
        kind = apdu[0] >> 4
        if kind == 1 and len(apdu) >= 2 and apdu[1] == 8:                          # Who-Is
            self.log.append((device.instance, "who-is"))
            r = _Reader(apdu[2:])
            if not r.done():
                low, high = _context_uint(r, 0), _context_uint(r, 1)
                if not low <= device.instance <= high:
                    return None
            return i_am(device)
        if kind == 0 and len(apdu) >= 4:
            invoke, service = apdu[2], apdu[3]
            if service != 12:
                self.log.append((device.instance, f"confirmed-service-{service}"))
                return reject_pdu(invoke, 9)                                       # unrecognized-service
            self.log.append((device.instance, "read-property"))
            r = _Reader(apdu[4:])
            number, _c, length, _o, _cl = _read_tag(r)
            packed = struct.unpack(">I", r.take(length))[0]
            prop = _context_uint(r, 1)
            index = _context_uint(r, 2) if not r.done() else None
            obj = ObjectId(packed >> 22, packed & 0x3FFFFF)
            fault = device.faults.get((obj.type, obj.instance, prop))
            result = fault if fault else device.read(obj, prop, index)
            if result[0] == "ok":
                return ack(invoke, obj, prop, index, result[1])
            if result[0] == "error":
                return error_pdu(invoke, result[1], result[2])
            return (reject_pdu if result[0] == "reject" else abort_pdu)(invoke, result[1])
        self.log.append((device.instance, f"pdu-type-{kind}"))
        return None


# ------------------------------------------------------------------------------------------------------ fixed fixture
def standard_site() -> list[SimDevice]:
    """Three deterministic devices: a full one, one with a US-style UTC offset and DST, and one with no clock."""
    ai, av, bi, msi, ao = k.ANALOG_INPUT, k.ANALOG_VALUE, k.BINARY_INPUT, k.MULTI_STATE_INPUT, k.ANALOG_OUTPUT
    d1 = SimDevice(1001, "AHU-Plant", [
        SimObject(ObjectId(ai, 1), "Supply Air Temp", 21.5, 62, description="supply air"),
        SimObject(ObjectId(ai, 2), "Return Air Temp F", 70.0, 64),
        SimObject(ObjectId(av, 1), "Fan Power", 1500.0, 47),
        SimObject(ObjectId(ai, 3), "Room Humidity", 48.0, 29),
        SimObject(ObjectId(bi, 1), "Fan Status", 1),
        SimObject(ObjectId(msi, 1), "Mode", 3),
        SimObject(ObjectId(ao, 1), "Damper Command", 40.0, 98),
        SimObject(ObjectId(ai, 4), "Faulty Sensor", 99.9, 62, flags=(False, True, False, False), reliability=2),
        SimObject(ObjectId(ai, 5), "Overridden Temp", 20.0, 62, flags=(False, False, True, False)),
        SimObject(ObjectId(ai, 6), "No Flags Temp", 19.0, 62, flags=None),
        SimObject(ObjectId(ai, 7), "In Alarm Temp", 30.0, 62, flags=(True, False, False, False)),
        SimObject(ObjectId(ai, 8), "Not A Number", float("nan"), 62),
    ], clock=datetime(2026, 12, 14, 12, 0, 0), utc_offset=0)
    d2 = SimDevice(2002, "Chiller-1", [
        SimObject(ObjectId(ai, 1), "Chilled Water Temp", 7.25, 62),
        SimObject(ObjectId(ai, 2), "Return Temp K", 285.15, 63),
    ], clock=datetime(2026, 12, 14, 7, 0, 0), utc_offset=300, dst=False)          # 07:00 local at UTC-5 = 12:00 UTC
    d3 = SimDevice(3003, "Meter-3", [SimObject(ObjectId(ai, 1), "Mains Power", 12.5, 48)], clock=None)
    return [d1, d2, d3]
