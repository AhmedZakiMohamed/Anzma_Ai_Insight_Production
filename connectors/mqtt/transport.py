"""TCP (optionally TLS) transport for MQTT: an outbound connection to ONE configured broker, bounded by deadlines.

Outbound policy (``connect``), applied to EVERY address the name resolves to before any connection is attempted:
  * link-local (including the cloud metadata address), unspecified and multicast addresses are never contacted (shared
    ``connectors.runner.service.peer_blocked``). If ANY resolved address is forbidden the whole name is refused (a name that also resolves
    to a forbidden address is treated as hostile, not skipped).
  * without TLS the broker must not be a public/global address: the password would cross the internet in clear.
  * allowed addresses are tried in resolver order (at most ``MAX_ADDRESSES``) within the one connect deadline, each getting an equal share of what remains; each is connected to
    directly by the checked IP (no second resolution). TLS verification is identical for every address and is never relaxed.
Private and loopback ranges are allowed (brokers are normally inside the site), as for the other adapters.
"""
from __future__ import annotations

import ipaddress
import socket
import ssl
import time
from typing import Protocol

from .codec import MAX_PACKET, MqttDecodeError, split_packet

DEFAULT_PORT, DEFAULT_TLS_PORT = 1883, 8883
MAX_ADDRESSES = 8


class TransportError(OSError):
    pass


class TransportTimeout(TimeoutError):
    pass


def parse_broker(text: str, tls: bool) -> tuple[str, int]:
    """``host`` or ``host:port`` (IPv4 literal or DNS name; IPv6 literals are not supported)."""
    host, _, port = str(text).strip().partition(":")
    try:
        number = int(port) if port else (DEFAULT_TLS_PORT if tls else DEFAULT_PORT)
    except ValueError:
        raise ValueError("broker port must be an integer") from None
    if not host or not 1 <= number <= 65535 or any(c.isspace() or ord(c) < 32 or c == ":" for c in host):
        raise ValueError("broker must be host or host:port")
    return host, number


class Transport(Protocol):
    def connect(self, timeout: float) -> None: ...
    def send(self, data: bytes) -> None: ...
    def recv_packet(self, deadline: float) -> tuple[int, int, bytes]: ...
    def close(self) -> None: ...
    # optional: ``pending_bytes() -> int`` (bytes of an incomplete packet held back); a transport without it reports none


class TcpTransport:
    def __init__(self, host: str, port: int, *, tls: bool = True, ca_file: str | None = None):
        self._host, self._port, self._tls, self._ca = host, port, tls, ca_file
        self._sock: socket.socket | None = None
        self._buffer = b""

    def _addresses(self) -> list[tuple[str, int]]:
        from connectors.runner.service import peer_blocked
        try:
            infos = socket.getaddrinfo(self._host, self._port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise TransportError(type(exc).__name__) from None
        found: list[tuple[str, int]] = []
        for _family, _type, _proto, _canon, address in infos:
            item = (address[0], address[1])
            if peer_blocked(item[0], strict=False):
                raise TransportError("broker address is in a forbidden range")
            if not self._tls and ipaddress.ip_address(item[0].split("%")[0]).is_global:
                raise TransportError("broker address is in a forbidden range: cleartext MQTT to a public address")
            if item not in found:
                found.append(item)
        if not found:
            raise TransportError("broker name did not resolve")
        return found[:MAX_ADDRESSES]

    def connect(self, timeout: float) -> None:
        deadline = time.monotonic() + timeout
        last = "TimeoutError"
        addresses = self._addresses()
        for index, (host, port) in enumerate(addresses):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            raw = None
            try:
                # one deadline for all addresses, shared fairly: a black-holed first address cannot use up the time of the others
                raw = socket.create_connection((host, port), timeout=remaining / (len(addresses) - index))
                if self._tls:
                    context = ssl.create_default_context(cafile=self._ca)      # certificate AND host name are verified
                    raw = context.wrap_socket(raw, server_hostname=self._host)
                self._sock = raw
                return
            except OSError as exc:                                              # includes ssl.SSLError: the class only, never the text
                last = type(exc).__name__
                if raw is not None:
                    raw.close()
        raise TransportError(last)

    def send(self, data: bytes) -> None:
        assert self._sock is not None
        try:
            self._sock.sendall(data)
        except OSError as exc:
            raise TransportError(type(exc).__name__) from None

    def recv_packet(self, deadline: float) -> tuple[int, int, bytes]:
        assert self._sock is not None
        while True:
            found = split_packet(self._buffer)
            if found:
                ptype, flags, body, used = found
                self._buffer = self._buffer[used:]
                return ptype, flags, body
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TransportTimeout("no packet in time")
            self._sock.settimeout(remaining)
            try:
                chunk = self._sock.recv(65536)
            except (socket.timeout, TimeoutError):
                raise TransportTimeout("no packet in time") from None
            except OSError as exc:
                raise TransportError(type(exc).__name__) from None
            if not chunk:
                raise TransportError("connection closed by the broker")
            self._buffer += chunk
            if len(self._buffer) > 2 * MAX_PACKET + 8:
                raise MqttDecodeError("receive buffer overflow")

    def pending_bytes(self) -> int:
        """Bytes received but not yet a complete packet (only an incomplete packet can remain: complete ones are returned first)."""
        return len(self._buffer)

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            finally:
                self._sock = None
