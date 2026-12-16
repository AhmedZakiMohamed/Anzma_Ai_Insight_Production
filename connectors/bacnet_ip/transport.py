"""UDP transport for BACnet/IP: send one datagram, accept only a matching reply from the address it was sent to.

Only unicast to an explicitly configured address is supported (no broadcast sweep, no multicast). Replies from any other source are
ignored, so a third host cannot inject an answer. Reads are bounded by a wall-clock deadline and by datagram size.
"""
from __future__ import annotations

import ipaddress
import socket
import time
from typing import Callable, Protocol, TypeVar

from .codec import MAX_PDU

T = TypeVar("T")
DEFAULT_PORT = 47808


class TransportError(OSError):
    pass


class TransportTimeout(TimeoutError):
    pass


def parse_address(text: str) -> tuple[str, int]:
    """``host`` or ``host:port`` (IPv4 literal or DNS name). Link-local, unspecified, multicast and broadcast targets are refused."""
    host, _, port = text.strip().partition(":")
    try:
        number = int(port) if port else DEFAULT_PORT
    except ValueError:
        raise ValueError("device address port must be an integer") from None
    if not host or not 1 <= number <= 65535:
        raise ValueError("device address must be host or host:port")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None                                             # a DNS name is resolved (and re-checked) when the transport is used
    if ip is not None and (ip.is_link_local or ip.is_unspecified or ip.is_multicast or str(ip) == "255.255.255.255"):
        raise ValueError("device address must be a unicast host (not link-local, multicast, unspecified or broadcast)")
    return host, number


class Transport(Protocol):
    def request(self, address: tuple[str, int], payload: bytes, accept: Callable[[bytes], "T | None"], timeout: float) -> T: ...
    def close(self) -> None: ...


class UdpTransport:
    def __init__(self, bind_host: str = "0.0.0.0"):
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.bind((bind_host, 0))

    def request(self, address, payload, accept, timeout):
        try:
            peer = socket.gethostbyname(address[0])
            ip = ipaddress.ip_address(peer)
            if ip.is_link_local or ip.is_unspecified or ip.is_multicast:
                raise TransportError("device address resolves to a forbidden range")
            self._sock.sendto(payload, (peer, address[1]))
        except OSError as exc:
            raise TransportError(type(exc).__name__) from None
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TransportTimeout("no reply in time")
            self._sock.settimeout(remaining)
            try:
                data, source = self._sock.recvfrom(MAX_PDU + 64)
            except socket.timeout:
                raise TransportTimeout("no reply in time") from None
            except OSError as exc:
                raise TransportError(type(exc).__name__) from None
            if source[0] != peer or source[1] != address[1]:
                continue                                      # not from the device we asked
            result = accept(data)
            if result is not None:
                return result

    def close(self) -> None:
        self._sock.close()
