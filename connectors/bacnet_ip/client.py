"""BACnet client: Who-Is and ReadProperty only (the codec can encode nothing else). Failures carry SDK ``ErrorCategory`` values."""
from __future__ import annotations

import threading
from typing import Any

from connectors.sdk import ConnectorFailure, ErrorCategory

from . import constants as k
from .codec import (BacnetDecodeError, DeviceError, IAm, ObjectId, ReadPropertyAck, decode_i_am, decode_response, encode_read_property,
                    encode_who_is)
from .transport import Transport, TransportError, TransportTimeout


def _device_failure(err: DeviceError) -> ConnectorFailure:
    diag = {"pdu": err.kind, "code": err.code, "error_class": err.error_class}
    if err.kind == "error":
        if err.error_class == k.ERROR_CLASS_SECURITY or err.code == k.ERROR_CODE_READ_ACCESS_DENIED:
            return ConnectorFailure(ErrorCategory.AUTHORIZATION, "the device denied read access", diagnostics=diag)
        if err.code == k.ERROR_CODE_UNKNOWN_PROPERTY:
            return ConnectorFailure(ErrorCategory.UNSUPPORTED_CAPABILITY, "the object does not support this property", diagnostics=diag)
        if err.code == k.ERROR_CODE_UNKNOWN_OBJECT:
            return ConnectorFailure(ErrorCategory.INVALID_SOURCE_DATA, "the device does not have this object", diagnostics=diag)
        return ConnectorFailure(ErrorCategory.PROTOCOL, "the device returned an error", diagnostics=diag)
    if err.kind == "abort" and err.code == k.ABORT_SEGMENTATION_NOT_SUPPORTED:
        return ConnectorFailure(ErrorCategory.UNSUPPORTED_CAPABILITY, "the reply needs segmentation, which is not supported", diagnostics=diag)
    return ConnectorFailure(ErrorCategory.PROTOCOL, f"the device {err.kind}ed the request" if err.kind == "reject" else
                            "the device aborted the request", diagnostics=diag)


class BacnetClient:
    def __init__(self, transport: Transport, *, timeout: float = 3.0, retries: int = 1):
        if not 0.05 <= timeout <= 60 or not 0 <= retries <= 5:
            raise ValueError("timeout must be 0.05-60 s and retries 0-5")
        self._transport, self._timeout, self._retries = transport, timeout, retries
        self._invoke, self._lock = 0, threading.Lock()   # one request in flight per client: the socket and invoke ids are shared

    def _exchange(self, address, payload, accept) -> Any:
        last: ConnectorFailure | None = None
        for _attempt in range(self._retries + 1):
            try:
                return self._transport.request(address, payload, accept, self._timeout)
            except TransportTimeout:
                last = ConnectorFailure(ErrorCategory.TIMEOUT, "the device did not answer in time")
            except TransportError:
                raise ConnectorFailure(ErrorCategory.CONNECTION, "the device could not be reached") from None
            except BacnetDecodeError:
                raise ConnectorFailure(ErrorCategory.PROTOCOL, "the device sent a malformed BACnet message") from None
        assert last is not None
        raise last

    def who_is(self, address: tuple[str, int], low: int | None = None, high: int | None = None) -> IAm:
        def accept(data: bytes):
            try:
                return decode_i_am(data)
            except BacnetDecodeError:
                return None          # noise on the port is not an answer; the deadline decides
        with self._lock:
            return self._exchange(address, encode_who_is(low, high), accept)

    def read_property(self, address: tuple[str, int], obj: ObjectId, prop: int, index: int | None = None) -> ReadPropertyAck:
        if prop not in k.READABLE_PROPERTIES:
            raise ConnectorFailure(ErrorCategory.UNSUPPORTED_CAPABILITY, "this property is not on the adapter's read allowlist")
        with self._lock:
            self._invoke = (self._invoke + 1) % 256
            invoke = self._invoke
            result = self._exchange(address, encode_read_property(invoke, obj, prop, index), lambda d: decode_response(d, invoke))
        if isinstance(result, DeviceError):
            raise _device_failure(result)
        if result.obj != obj or result.prop != prop:
            raise ConnectorFailure(ErrorCategory.PROTOCOL, "the reply does not match the request")
        return result
