"""Deterministic MQTT 3.1.1 broker simulator for tests and demos. NOT used by the adapter (a contract test enforces that).

A loopback TCP broker with ONE user, retained messages and exact-or-wildcard subscriptions. It logs the type of every packet a client
sends (``received_types``) so a test can prove the adapter sent only CONNECT, SUBSCRIBE, PUBACK and DISCONNECT, never a PUBLISH.
Behaviours are plain attributes set by the test: ``connack_code``, ``silent`` (accept, never answer), ``garbage`` (answer with junk),
``drop_after_connack``, ``suback_refuse`` (topics refused), ``extra`` (messages sent without a matching subscription), ``qos`` (1 sends
QoS 1 publishes and expects PUBACK), ``delay``.
Realism switches: ``enforce_keepalive`` (drop a client silent for 1.5x its CONNECT keep-alive, MQTT 3.1.1 s3.1.2.10), ``ignore_pings`` (never
answer PINGREQ), ``fragment`` (send every packet in chunks of that many bytes with a short pause, to exercise reassembly) and ``tls`` (a
(certfile, keyfile) pair: serve TLS). Counting scenarios: ``burst`` (topic -> several live messages sent after the retained ones), ``extra_first`` (send the unsolicited ``extra`` messages
BEFORE the retained ones), ``tail`` (raw bytes sent last, e.g. the first half of a packet, then silence) and ``close_after_messages`` (close the
connection once every message has been sent). Client-id takeover is always on: a second CONNECT with a client id already connected drops the first
connection (s3.1.4) and is recorded in ``takeovers``.
"""
from __future__ import annotations

import socket
import ssl
import threading
import time
from dataclasses import dataclass, field

from . import codec

_time_sleep = time.sleep


def _text(value: str) -> bytes:
    raw = value.encode("utf-8")
    return len(raw).to_bytes(2, "big") + raw


def publish_packet(topic: str, payload: bytes, retain: bool = True, qos: int = 0, packet_id: int = 7) -> bytes:
    body = _text(topic) + (packet_id.to_bytes(2, "big") if qos else b"") + payload
    return bytes([(codec.PUBLISH << 4) | (qos << 1) | int(retain)]) + codec._remaining(len(body)) + body


def _matches(flt: str, topic: str) -> bool:
    f, t = flt.split("/"), topic.split("/")
    for i, part in enumerate(f):
        if part == "#":
            return True
        if i >= len(t) or (part != "+" and part != t[i]):
            return False
    return len(f) == len(t)


def _read_text(body: bytes, at: int) -> tuple[str, int]:
    n = int.from_bytes(body[at:at + 2], "big")
    return body[at + 2:at + 2 + n].decode("utf-8"), at + 2 + n


@dataclass
class MqttSimulator:
    username: str = "anzma"
    password: str = "s3cret-pw"
    retained: dict[str, bytes] = field(default_factory=dict)
    connack_code: int = 0
    silent: bool = False
    garbage: bool = False
    drop_after_connack: bool = False
    suback_refuse: tuple[str, ...] = ()
    extra: dict[str, bytes] = field(default_factory=dict)
    burst: dict[str, list[bytes]] = field(default_factory=dict)
    extra_first: bool = False
    tail: bytes = b""
    close_after_messages: bool = False
    qos: int = 0
    delay: float = 0.0
    received_types: list[int] = field(default_factory=list)
    connections: int = 0
    seen_client_ids: list[str] = field(default_factory=list)
    seen_credentials: list[tuple[str, str]] = field(default_factory=list)
    acked: list[int] = field(default_factory=list)
    enforce_keepalive: bool = False
    ignore_pings: bool = False
    fragment: int = 0
    tls: tuple[str, str] | None = None
    pings: int = 0
    keepalive_expired: int = 0
    takeovers: list[str] = field(default_factory=list)
    _active: dict = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def start(self) -> "MqttSimulator":
        self._server = socket.socket()
        self._server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._server.bind(("127.0.0.1", 0))
        self._server.listen(16)
        self._stop = threading.Event()
        self._threads = [threading.Thread(target=self._accept, daemon=True)]
        self._threads[0].start()
        return self

    @property
    def port(self) -> int:
        return self._server.getsockname()[1]

    @property
    def address(self) -> str:
        return f"127.0.0.1:{self.port}"

    def stop(self) -> None:
        self._stop.set()
        try:
            self._server.close()
        except OSError:
            pass

    def _send(self, conn, data: bytes) -> None:
        if not self.fragment:
            conn.sendall(data)
            return
        for i in range(0, len(data), self.fragment):
            conn.sendall(data[i:i + self.fragment])
            _time_sleep(0.002)

    def _accept(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._server.accept()
            except OSError:
                return
            t = threading.Thread(target=self._serve, args=(conn,), daemon=True)
            t.start()

    def _serve(self, conn: socket.socket) -> None:
        buffer, cid, keepalive, last_rx = b"", None, 0, time.monotonic()
        self.connections += 1
        try:
            if self.tls:
                conn.settimeout(2)
                context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                context.load_cert_chain(*self.tls)
                conn = context.wrap_socket(conn, server_side=True)
            conn.settimeout(0.2)
            while not self._stop.is_set():
                found = codec.split_packet(buffer)
                if not found:
                    try:
                        chunk = conn.recv(4096)
                    except (socket.timeout, TimeoutError):
                        if self.enforce_keepalive and keepalive and time.monotonic() - last_rx > 1.5 * keepalive:
                            self.keepalive_expired += 1
                            return
                        continue
                    if not chunk:
                        return
                    buffer += chunk
                    continue
                ptype, flags, body, used = found
                buffer = buffer[used:]
                last_rx = time.monotonic()
                self.received_types.append(ptype)
                if self.silent:
                    continue
                if self.delay:
                    time.sleep(self.delay)
                if self.garbage:
                    self._send(conn, b"\xff\xff\xff\xff\xff\xff")
                    return
                if ptype == codec.CONNECT:
                    code, cid, keepalive = self._check_connect(body)
                    if code == 0:
                        with self._lock:
                            old = self._active.get(cid)
                            self._active[cid] = conn
                        if old is not None and old is not conn:
                            self.takeovers.append(cid)
                            try:
                                old.close()
                            except OSError:
                                pass
                    self._send(conn, bytes([codec.CONNACK << 4, 2, 0, code]))
                    if code or self.drop_after_connack:
                        return
                elif ptype == codec.SUBSCRIBE:
                    pid, at, filters = int.from_bytes(body[:2], "big"), 2, []
                    while at < len(body):
                        flt, at = _read_text(body, at)
                        filters.append(flt)
                        at += 1
                    codes = bytes(0x80 if f in self.suback_refuse else 0 for f in filters)
                    self._send(conn, bytes([codec.SUBACK << 4]) + codec._remaining(2 + len(codes)) + pid.to_bytes(2, "big") + codes)
                    if self.extra_first:
                        for topic, payload in sorted(self.extra.items()):
                            self._send(conn, publish_packet(topic, payload, False))
                    for flt in filters:
                        if flt in self.suback_refuse:
                            continue
                        for topic, payload in sorted(self.retained.items()):
                            if _matches(flt, topic):
                                self._send(conn, publish_packet(topic, payload, True, self.qos))
                        for topic, payloads in sorted(self.burst.items()):
                            if _matches(flt, topic):
                                for payload in payloads:
                                    self._send(conn, publish_packet(topic, payload, False, self.qos))
                    if not self.extra_first:
                        for topic, payload in sorted(self.extra.items()):
                            self._send(conn, publish_packet(topic, payload, False))
                    if self.tail:
                        self._send(conn, self.tail)
                    if self.close_after_messages:
                        return
                elif ptype == codec.PINGREQ:
                    self.pings += 1
                    if not self.ignore_pings:
                        self._send(conn, bytes([codec.PINGRESP << 4, 0]))
                elif ptype == codec.PUBACK:
                    self.acked.append(int.from_bytes(body[:2], "big"))
                elif ptype == codec.DISCONNECT:
                    return
        except (OSError, ValueError, IndexError, ssl.SSLError):   # junk from a client (e.g. a TLS hello to a plain broker) just ends the session
            return
        finally:
            with self._lock:
                if cid is not None and self._active.get(cid) is conn:
                    del self._active[cid]
            try:
                conn.close()
            except OSError:
                pass

    def _check_connect(self, body: bytes) -> tuple[int, str, int]:
        _name, at = _read_text(body, 0)
        level, flags = body[at], body[at + 1]
        keepalive = int.from_bytes(body[at + 2:at + 4], "big")
        at += 4                                              # level, flags, keepalive
        cid, at = _read_text(body, at)
        self.seen_client_ids.append(cid)
        user = pw = ""
        if flags & 0x80:
            user, at = _read_text(body, at)
        if flags & 0x40:
            pw, at = _read_text(body, at)
        self.seen_credentials.append((user, pw))
        if self.connack_code:
            return self.connack_code, cid, keepalive
        if level != 4:
            return 1, cid, keepalive
        return (0 if (user, pw) == (self.username, self.password) else 4), cid, keepalive
