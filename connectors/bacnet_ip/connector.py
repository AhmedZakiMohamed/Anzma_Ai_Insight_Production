"""BACnet/IP connector: lifecycle, read-only discovery of devices/objects/properties, and current-value reads.

Implements ConnectorLifecycle, AssetDiscoveryConnector (discovery.assets, discovery.points) and CurrentTelemetryConnector
(telemetry.current) from the SDK. Every BACnet-specific rule (ids, data types, units, device clock, status flags) lives here.

Ids: device asset ``bacnet-device:<instance>``; point ``bacnet:<device>/<object-type>/<instance>``.
Honesty rules: a value with no usable device clock has no sample time and is never stamped with the local clock; a missing
status-flags property means quality is unknown (never GOOD); a data type the adapter does not understand is passed through as-is so
the engine drops and counts it.
"""
from __future__ import annotations

import logging
import re
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, time as dtime, timedelta, timezone
from pathlib import Path
from typing import Any

from connectors.sdk import (ConnectionTest, ConnectorFailure, ConnectorHealth, ConnectorManifest, ErrorCategory, ExternalAsset,
                            ExternalNode, ExternalPoint, Page, TelemetryReading, load_manifest)

from . import constants as k
from .client import BacnetClient
from .codec import BitString, Enumerated, IAm, ObjectId, Unsigned
from .config import BacnetConfig
from .transport import Transport, UdpTransport

log = logging.getLogger("anzma.connectors.bacnet_ip")
MANIFEST = load_manifest(Path(__file__).with_name("manifest.json"))
MAX_LIMIT = 1000
_POINT = re.compile(r"bacnet:(\d{1,7})/([a-z-]{1,32})/(\d{1,7})")
_DEVICE = re.compile(r"bacnet-device:(\d{1,7})")


def device_asset_id(instance: int) -> str:
    return f"bacnet-device:{instance}"


def point_id(device: int, obj: ObjectId) -> str:
    return f"bacnet:{device}/{k.OBJECT_TYPE_NAMES[obj.type]}/{obj.instance}"


def parse_point_id(text: str) -> tuple[int, ObjectId]:
    match = _POINT.fullmatch(text) if isinstance(text, str) else None
    if not match or match.group(2) not in k.OBJECT_TYPE_IDS:
        raise ValueError("not a BACnet point id")
    return int(match.group(1)), ObjectId(k.OBJECT_TYPE_IDS[match.group(2)], int(match.group(3)))


def state_token(flags: BitString | None, reliability: int | None) -> str | None:
    """Deterministic token for status-flags + reliability, or None when the device reported no flags (quality unknown)."""
    if flags is None:
        return None
    names = ((k.FLAG_IN_ALARM, "in_alarm"), (k.FLAG_FAULT, "fault"), (k.FLAG_OVERRIDDEN, "overridden"),
             (k.FLAG_OUT_OF_SERVICE, "out_of_service"))
    active = [name for bit, name in names if bit < len(flags.bits) and flags.bits[bit]]
    if reliability not in (None, 0):
        active.append("reliability_" + k.RELIABILITY_NAMES.get(reliability, f"code_{reliability}"))
    return "+".join(sorted(active)) or "normal"


def adapter_quality(token: str | None) -> str:
    """The adapter's own SDK-level rule (NOT what Core receives; that is the Site Mapping's explicit quality rules)."""
    if token is None:
        return "UNKNOWN"
    if "fault" in token or "reliability_" in token:
        return "BAD"
    if "overridden" in token or "out_of_service" in token:
        return "UNCERTAIN"
    return "GOOD"


@dataclass(frozen=True)
class BacnetReading:
    point_id: str
    value: Any
    state: str | None
    sample_time: datetime | None       # device clock, UTC; None when the device offered no usable clock
    unit_code: int | None = None


@dataclass
class ReadResult:
    readings: list[BacnetReading] = field(default_factory=list)
    failed: Counter = field(default_factory=Counter)   # reason -> points


@dataclass
class DiscoveryReport:
    unresponsive: int = 0
    duplicate_instances: int = 0
    skipped_object_types: int = 0
    truncated: bool = False

    @property
    def complete(self) -> bool:
        return not (self.unresponsive or self.duplicate_instances or self.truncated)

    def reasons(self) -> str:
        parts = [f"{n} {w}" for n, w in ((self.unresponsive, "unresponsive device(s)"), (self.duplicate_instances, "duplicate device instance(s)"),
                                         (int(self.truncated), "object list truncated")) if n]
        return ", ".join(parts) or "none"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _first(ack) -> Any:
    return ack.values[0] if ack.values else None


class BacnetIpConnector:
    manifest: ConnectorManifest = MANIFEST

    def __init__(self, config: BacnetConfig, transport: Transport | None = None):
        self._config = config
        self._transport = transport or UdpTransport()
        self._client = BacnetClient(self._transport, timeout=config.timeout, retries=config.retries)
        self._devices: dict[int, tuple[tuple[str, int], IAm]] = {}
        self.report = DiscoveryReport()
        self._last_ok: str | None = None

    def __repr__(self) -> str:
        return "BacnetIpConnector(...)"

    def close(self) -> None:
        self._transport.close()

    # -- device identification ---------------------------------------------------------------------------------------------------
    def _identify(self) -> tuple[dict[int, tuple[tuple[str, int], IAm]], int, int]:
        """Unicast Who-Is to every configured address. Returns (devices by instance, unresponsive, duplicates)."""
        found: dict[int, tuple[tuple[str, int], IAm]] = {}
        unresponsive = duplicates = 0
        for address in self._config.devices:
            try:
                iam = self._client.who_is(address)
            except ConnectorFailure as exc:
                if exc.category not in (ErrorCategory.TIMEOUT, ErrorCategory.CONNECTION, ErrorCategory.PROTOCOL):
                    raise
                unresponsive += 1
                continue
            if iam.device.instance in found:
                duplicates += 1                      # two addresses claiming one instance: the second is not trusted
                continue
            found[iam.device.instance] = (address, iam)
        self._devices = found
        return found, unresponsive, duplicates

    def _device(self, instance: int) -> tuple[tuple[str, int], IAm]:
        if instance not in self._devices:
            _found, unresponsive, _dup = self._identify()
            if instance not in self._devices and unresponsive:
                # it may be one of the silent ones: transient, so retryable (not "no such device")
                raise ConnectorFailure(ErrorCategory.TIMEOUT, "a configured device did not answer")
        try:
            return self._devices[instance]
        except KeyError:
            raise ConnectorFailure(ErrorCategory.INVALID_SOURCE_DATA, "no configured address answered for this device") from None

    # -- lifecycle ---------------------------------------------------------------------------------------------------------------
    def test_connection(self) -> ConnectionTest:
        started, checked_at, caps = time.monotonic(), _now(), self.manifest.capabilities
        found, unresponsive, _dup = self._identify()
        ms = int((time.monotonic() - started) * 1000)
        if unresponsive == 0 and found:
            self._last_ok = checked_at
            return ConnectionTest(True, checked_at, caps, ms)
        code = "TIMEOUT" if not found else "DEVICE_UNREACHABLE"
        return ConnectionTest(False, checked_at, caps, ms, code, f"{unresponsive} of {len(self._config.devices)} device(s) did not answer.")

    def health(self) -> ConnectorHealth:
        started, checked_at = time.monotonic(), _now()
        found, unresponsive, _dup = self._identify()
        ms = int((time.monotonic() - started) * 1000)
        if not found:
            return ConnectorHealth("DISCONNECTED", checked_at, self._last_ok, checked_at, "TIMEOUT", "No configured device answered.", ms)
        self._last_ok = checked_at
        if unresponsive:
            return ConnectorHealth("DEGRADED", checked_at, checked_at, None, "DEVICES_UNRESPONSIVE",
                                   f"{unresponsive} of {len(self._config.devices)} device(s) did not answer.", ms)
        return ConnectorHealth("CONNECTED", checked_at, checked_at, None, None, None, ms)

    # -- discovery ---------------------------------------------------------------------------------------------------------------
    @staticmethod
    def _limit(limit: int) -> None:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_LIMIT:
            raise ConnectorFailure(ErrorCategory.UNCLASSIFIED, f"limit must be between 1 and {MAX_LIMIT}", retryable=False)

    def _optional(self, address, obj: ObjectId, prop: int) -> Any:
        """A property that may legitimately be absent: unsupported/unknown reads as None; any other failure is raised."""
        try:
            return _first(self._client.read_property(address, obj, prop))
        except ConnectorFailure as exc:
            if exc.category in (ErrorCategory.UNSUPPORTED_CAPABILITY, ErrorCategory.INVALID_SOURCE_DATA):
                return None
            raise

    def discover_assets(self, *, cursor: str | None = None, limit: int = 100) -> Page[ExternalAsset]:
        self._limit(limit)
        if cursor is None:
            found, unresponsive, dup = self._identify()
            self.report = DiscoveryReport(unresponsive=unresponsive, duplicate_instances=dup)
            ordered = sorted(found)
        else:
            ordered = sorted(self._devices)
        try:
            start = int(cursor) if cursor is not None else 0
            if start < 0:
                raise ValueError
        except ValueError:
            raise ConnectorFailure(ErrorCategory.UNCLASSIFIED, "invalid cursor", retryable=False) from None
        items = []
        for instance in ordered[start:start + limit]:
            address, iam = self._devices[instance]
            obj = ObjectId(k.DEVICE, instance)
            name = self._optional(address, obj, k.OBJECT_NAME)
            vendor = self._optional(address, obj, k.VENDOR_NAME)
            model = self._optional(address, obj, k.MODEL_NAME)
            meta = {"address": f"{address[0]}:{address[1]}", "vendor_id": iam.vendor_id, "max_apdu": iam.max_apdu,
                    "segmentation": iam.segmentation, "vendor_name": vendor if isinstance(vendor, str) else None,
                    "model_name": model if isinstance(model, str) else None}
            items.append(ExternalAsset(device_asset_id(instance), "bacnet_device", name if isinstance(name, str) else None,
                                       None, None, {k_: v for k_, v in meta.items() if v is not None}))
        end = start + limit
        return Page(tuple(items), str(end) if end < len(ordered) else None, self.report.complete)

    def discover_nodes(self, *, cursor: str | None = None, limit: int = 100) -> Page[ExternalNode]:
        """The raw tree (inventory/1.2). BACnet has NO folder, network or router level in this connector: the tree is the flat
        list of devices, each with parent None and its BACnet type unchanged. A device is by BACnet's own model the holder of its
        objects, so ``holds_points`` is True; whether any point is then found is ``discover_points`` and Discovery's business."""
        page = self.discover_assets(cursor=cursor, limit=limit)
        return Page(tuple(ExternalNode(a.external_id, a.asset_type, a.name, a.parent_external_id, a.location, a.metadata,
                                       holds_points=True) for a in page.items), page.next_cursor, page.complete)

    def discover_points(self, asset_external_id: str, *, cursor: str | None = None, limit: int = 100) -> Page[ExternalPoint]:
        self._limit(limit)
        match = _DEVICE.fullmatch(asset_external_id) if isinstance(asset_external_id, str) else None
        if not match:
            raise ConnectorFailure(ErrorCategory.INVALID_SOURCE_DATA, "not a BACnet device id", retryable=False)
        instance = int(match.group(1))
        address, _iam = self._device(instance)
        device = ObjectId(k.DEVICE, instance)
        try:
            index = int(cursor) if cursor is not None else 1
            if index < 1:
                raise ValueError
        except ValueError:
            raise ConnectorFailure(ErrorCategory.UNCLASSIFIED, "invalid cursor", retryable=False) from None
        count_value = _first(self._client.read_property(address, device, k.OBJECT_LIST, 0))
        if not isinstance(count_value, Unsigned):
            raise ConnectorFailure(ErrorCategory.PROTOCOL, "the object list length is not an unsigned number")
        count = min(count_value.value, self._config.max_objects)
        if cursor is None:
            self.report = DiscoveryReport(truncated=count_value.value > self._config.max_objects)
        items: list[ExternalPoint] = []
        last = index - 1
        while last < count and len(items) < limit:
            last += 1
            entry = _first(self._client.read_property(address, device, k.OBJECT_LIST, last))
            if not isinstance(entry, ObjectId):
                raise ConnectorFailure(ErrorCategory.PROTOCOL, "an object list entry is not an object identifier")
            if entry.type == k.DEVICE:
                continue                                     # the device object itself is the asset, not a point
            if entry.type not in k.OBJECT_TYPE_NAMES:
                self.report.skipped_object_types += 1
                continue
            name = self._optional(address, entry, k.OBJECT_NAME)
            units = self._optional(address, entry, k.UNITS) if entry.type in (k.ANALOG_INPUT, k.ANALOG_OUTPUT, k.ANALOG_VALUE) else None
            code = units.value if isinstance(units, Enumerated) else None
            meta = {"object_type": k.OBJECT_TYPE_NAMES[entry.type], "object_instance": entry.instance,
                    "readable_as_telemetry": entry.type in k.TELEMETRY_TYPES}
            if code is not None:
                meta["units_code"] = code
                if code in k.UNIT_NAMES:
                    meta["units_name"] = k.UNIT_NAMES[code]
            items.append(ExternalPoint(point_id(instance, entry), asset_external_id,
                                       "real" if entry.type <= k.ANALOG_VALUE else "boolean" if entry.type <= k.BINARY_VALUE else "unsigned",
                                       name if isinstance(name, str) else None, k.UNIT_TOKENS.get(code) if code is not None else None, meta))
        return Page(tuple(items), str(last + 1) if last < count else None, self.report.complete)

    # -- telemetry ---------------------------------------------------------------------------------------------------------------
    def _device_clock(self, address, device: ObjectId) -> datetime | None:
        """UTC time of the device's own clock, or None when the device has no usable clock. Local_Date/Local_Time are the device's local
        time; UTC_Offset is minutes with BACnet's sign (UTC = local standard time + offset); DST subtracts the extra hour."""
        day, clock = self._optional(address, device, k.LOCAL_DATE), self._optional(address, device, k.LOCAL_TIME)
        offset = self._optional(address, device, k.UTC_OFFSET)
        dst = self._optional(address, device, k.DST_STATUS)
        if not isinstance(day, date) or not isinstance(clock, dtime) or isinstance(offset, bool) or not isinstance(offset, int):
            return None
        local = datetime.combine(day, clock)
        return (local + timedelta(minutes=offset - (60 if dst is True else 0))).replace(tzinfo=timezone.utc)

    @staticmethod
    def _value(raw: Any) -> Any:
        if isinstance(raw, (Unsigned, Enumerated)):
            return raw.value
        return raw        # float, bool, str, ...: unchanged; the engine drops what is not a finite number

    def read_points(self, point_ids: tuple[str, ...]) -> ReadResult:
        """Read present-value, status-flags and reliability for each point, with the device clock read once per device per call."""
        if len(point_ids) > MAX_LIMIT:
            raise ConnectorFailure(ErrorCategory.UNCLASSIFIED, f"at most {MAX_LIMIT} points per read", retryable=False)
        result, clocks = ReadResult(), {}
        parsed: list[tuple[str, int, ObjectId]] = []
        for pid in point_ids:
            try:
                device, obj = parse_point_id(pid)
            except ValueError:
                result.failed["invalid_point_id"] += 1
                continue
            if obj.type not in k.TELEMETRY_TYPES:
                result.failed["not_a_telemetry_object"] += 1
                continue
            parsed.append((pid, device, obj))
        down: set[int] = set()
        for pid, device, obj in parsed:
            if device in down:
                result.failed["device_unreachable"] += 1
                continue
            try:
                address, _iam = self._device(device)
                if device not in clocks:
                    clocks[device] = self._device_clock(address, ObjectId(k.DEVICE, device))
                value = _first(self._client.read_property(address, obj, k.PRESENT_VALUE))
                flags = self._optional(address, obj, k.STATUS_FLAGS)
                reliability = self._optional(address, obj, k.RELIABILITY)
                units = self._optional(address, obj, k.UNITS) if obj.type <= k.ANALOG_VALUE else None
            except ConnectorFailure as exc:
                if exc.category in (ErrorCategory.TIMEOUT, ErrorCategory.CONNECTION):
                    down.add(device)
                    result.failed["device_unreachable"] += 1
                else:
                    result.failed[exc.category.value.lower()] += 1
                continue
            result.readings.append(BacnetReading(
                pid, self._value(value), state_token(flags if isinstance(flags, BitString) else None,
                                                     reliability.value if isinstance(reliability, Enumerated) else None),
                clocks[device], units.value if isinstance(units, Enumerated) else None))
        return result

    def read_current(self, point_external_ids: tuple[str, ...]) -> tuple[TelemetryReading, ...]:
        """SDK view: one TelemetryReading per point that has a numeric value AND a device-clock sample time."""
        result = self.read_points(tuple(point_external_ids))
        if not result.readings and result.failed.get("device_unreachable"):
            raise ConnectorFailure(ErrorCategory.TIMEOUT, "no device answered")
        out = []
        for r in result.readings:
            if r.sample_time is None or isinstance(r.value, bool) or not isinstance(r.value, (int, float)):
                continue
            out.append(TelemetryReading(r.point_id, r.sample_time.isoformat(timespec="seconds").replace("+00:00", "Z"), r.value,
                                        k.UNIT_TOKENS.get(r.unit_code) if r.unit_code is not None else None, adapter_quality(r.state)))
        return tuple(out)
