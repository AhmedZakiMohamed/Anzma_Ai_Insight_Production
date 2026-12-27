"""MQTT client: connect, subscribe, collect a bounded window of messages, disconnect. Failures carry SDK categories. Polls subscribe to exact
topics; only ``list_topics`` (discovery) uses a wildcard filter, and it keeps topic names, never payloads.

Keep-alive (MQTT 3.1.1 s3.1.2.10, s3.12, s3.13): CONNECT declares ``keepalive`` seconds. While a window is open the client sends PINGREQ whenever
half the keep-alive has passed since it last sent anything, and requires a PINGRESP within the broker response ``timeout``; no PINGRESP in
time is a retryable TIMEOUT (the connection is treated as dead). Client identity: ``<base>-p`` for polling sessions and ``<base>-h`` for health
sessions (``<base>-d`` for discovery), so a health check never takes over a running poll (s3.1.4: a second connection with one client id drops the first).
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable

from connectors.sdk import ConnectorFailure, ErrorCategory

from . import codec
from .transport import Transport, TransportError, TransportTimeout

CONNACK_REFUSALS = {1: (ErrorCategory.PROTOCOL, "the broker does not support MQTT 3.1.1"),
                    2: (ErrorCategory.UNCLASSIFIED, "the broker rejected the client identifier"),
                    3: (ErrorCategory.CONNECTION, "the broker is unavailable"),
                    4: (ErrorCategory.AUTHENTICATION, "the broker rejected the username or password"),
                    5: (ErrorCategory.AUTHORIZATION, "the broker refused this client")}


@dataclass
class Collected:
    messages: dict[str, codec.Publish]      # latest message per topic
    received: int = 0                       # every PUBLISH seen. Invariant: received == len(messages) + superseded + ignored
    ignored: int = 0                        # unsolicited: messages on topics that were not subscribed (a broker should not send them)
    truncated: bool = False                 # the message cap was reached before the window closed
    refused: tuple[str, ...] = ()           # topics the broker refused in SUBACK
    pings: int = 0                          # PINGREQs sent during the window
    superseded: int = 0                     # messages on a mapped topic replaced by a later one in the same window (latest wins)
    partial_at_deadline: bool = False       # the window closed while one packet was only partly received


class MqttClient:
    def __init__(self, transport_factory: Callable[[], Transport], username: str, password: str, *, client_id: str,
                 timeout: float, listen_seconds: float, max_messages: int, keepalive: int = 30):
        self._factory, self._user, self._password, self._cid = transport_factory, username, password, client_id
        self._timeout, self._listen, self._max, self._keepalive = timeout, listen_seconds, max_messages, keepalive

    def __repr__(self) -> str:
        return "MqttClient(...)"

    def _open(self, role: str) -> Transport:
        transport = self._factory()
        try:
            transport.connect(self._timeout)
            transport.send(codec.encode_connect(f"{self._cid}-{role}", self._user, self._password, self._keepalive))
            deadline = time.monotonic() + self._timeout
            ptype, _flags, body = transport.recv_packet(deadline)
            if ptype != codec.CONNACK:
                raise ConnectorFailure(ErrorCategory.PROTOCOL, "the broker did not answer CONNECT with CONNACK")
            _session, code = codec.decode_connack(body)
            if code:
                category, message = CONNACK_REFUSALS.get(code, (ErrorCategory.PROTOCOL, "the broker refused the connection"))
                raise ConnectorFailure(category, message, diagnostics={"connack": code})
            return transport
        except BaseException as exc:
            transport.close()
            raise self._classify(exc) from None

    @staticmethod
    def _classify(exc: BaseException) -> BaseException:
        if isinstance(exc, ConnectorFailure):
            return exc
        if isinstance(exc, TransportTimeout):
            return ConnectorFailure(ErrorCategory.TIMEOUT, "the broker did not answer in time")
        if isinstance(exc, TransportError):
            return ConnectorFailure(ErrorCategory.CONNECTION, "the broker could not be reached")
        if isinstance(exc, codec.MqttDecodeError):
            return ConnectorFailure(ErrorCategory.PROTOCOL, "the broker sent a malformed MQTT packet")
        return exc

    @staticmethod
    def _with_context(exc: BaseException, result: "Collected", topics: int, subscribed: bool) -> BaseException:
        """A failure after the subscription was sent still fails the WHOLE poll (an outage must reach backoff and the circuit); the message says
        what had arrived and was therefore not delivered, because the runtime stores the message text, not the diagnostics."""
        if not subscribed or not isinstance(exc, ConnectorFailure):
            return exc
        return ConnectorFailure(exc.category, f"{exc.message} (after {result.received} message(s) covering {len(result.messages)} of "
                                f"{topics} topic(s); none were delivered)", retryable=exc.retryable, diagnostics=exc.diagnostics)

    def ping(self) -> None:
        """Open a session and close it again: proves reachability and credentials without subscribing to anything."""
        transport = self._open("h")
        try:
            transport.send(codec.DISCONNECT_PACKET)
        except TransportError:
            pass
        finally:
            transport.close()

    def collect(self, topics: tuple[str, ...]) -> Collected:
        """Subscribe to exactly ``topics`` and keep the latest message per topic until all have answered or the window closes."""
        wanted = set(topics)
        mapped = frozenset(topics)
        if not wanted or any(not codec.valid_topic_name(t) for t in wanted):
            raise ConnectorFailure(ErrorCategory.UNCLASSIFIED, "topics must be exact MQTT topic names", retryable=False)
        return self._collect("p", tuple(sorted(wanted)), mapped, self._listen)

    def list_topics(self, topic_filter: str, seconds: float, keep: Callable[[str], bool], cap: int) -> Collected:
        """Listen for the whole window and keep the NAMES of at most ``cap`` topics that pass ``keep`` (``messages`` values are None)."""
        return self._collect("d", (topic_filter,), frozenset(), seconds, keep, cap)

    def _collect(self, role: str, filters: tuple[str, ...], mapped: frozenset[str], listen: float,
                 keep: Callable[[str], bool] | None = None, cap: int = 0) -> Collected:
        wanted = set(filters)
        listing = keep is not None
        transport = self._open(role)
        result = Collected({})
        half = self._keepalive / 2
        subscribed = ended_by_window = False
        try:
            transport.send(codec.encode_subscribe(1, filters))
            subscribed = True
            last_send = time.monotonic()
            end = last_send + listen
            pending: float | None = None          # deadline for the PINGRESP of a PINGREQ in flight
            acked = False
            while True:
                now = time.monotonic()
                if now >= end:
                    ended_by_window = True
                    break
                if pending is not None and now >= pending:
                    raise ConnectorFailure(ErrorCategory.TIMEOUT, "the broker did not answer PINGREQ in time")
                if pending is None and now >= last_send + half:
                    transport.send(codec.PINGREQ_PACKET)
                    last_send, pending, result.pings = now, now + self._timeout, result.pings + 1
                try:
                    ptype, flags, body = transport.recv_packet(min(end, pending if pending is not None else last_send + half))
                except TransportTimeout:
                    continue
                if ptype == codec.PINGRESP:
                    pending = None
                elif ptype == codec.SUBACK:
                    pid, codes = codec.decode_suback(body)
                    if pid != 1 or len(codes) != len(wanted):
                        raise ConnectorFailure(ErrorCategory.PROTOCOL, "the SUBACK does not match the SUBSCRIBE")
                    acked = True
                    result.refused = tuple(t for t, c in zip(sorted(wanted), codes) if c == 0x80)
                    wanted -= set(result.refused)
                    if not wanted:
                        break
                elif ptype == codec.PUBLISH:
                    msg = codec.decode_publish(flags, body, 65535 if listing else codec.MAX_TOPIC)   # a long name is skipped, not fatal
                    if msg.qos == 2:
                        raise ConnectorFailure(ErrorCategory.PROTOCOL, "the broker sent QoS 2 although QoS 0 was requested")
                    if msg.qos == 1 and msg.packet_id:
                        transport.send(codec.encode_puback(msg.packet_id))
                        last_send = time.monotonic()
                    result.received += 1
                    if listing:
                        if keep(msg.topic) and msg.topic not in result.messages:
                            if len(result.messages) < cap:
                                result.messages[msg.topic] = None          # the name only; the payload is dropped unread
                            else:
                                result.truncated = True
                        continue
                    if msg.topic not in mapped:
                        result.ignored += 1
                        if result.ignored >= self._max:          # a flood of unsolicited messages still ends the window, and says so
                            result.truncated = True
                            break
                    else:
                        if msg.topic in result.messages:
                            result.superseded += 1               # latest wins, as before: the earlier one is counted, not kept
                        result.messages[msg.topic] = msg
                    if acked and wanted <= set(result.messages):
                        break                                    # every wanted topic answered: nothing is cut off, even if the cap is also reached
                    if msg.topic in mapped and result.received - result.ignored >= self._max:     # the cap is on MAPPED messages only
                        result.truncated = True
                        break
                else:
                    raise ConnectorFailure(ErrorCategory.PROTOCOL, "the broker sent an unexpected packet")
            # only a window that ran to its natural end can have cut a packet off; an early break leaves unread bytes that are not "partial"
            if ended_by_window and getattr(transport, "pending_bytes", lambda: 0)() > 0:
                result.partial_at_deadline = True
            if not acked:
                raise ConnectorFailure(ErrorCategory.TIMEOUT, "the broker did not acknowledge the subscription")
            return result
        except BaseException as exc:
            raise self._with_context(self._classify(exc), result, len(mapped), subscribed and not listing) from None
        finally:
            try:
                transport.send(codec.DISCONNECT_PACKET)
            except (TransportError, AssertionError):
                pass
            transport.close()
