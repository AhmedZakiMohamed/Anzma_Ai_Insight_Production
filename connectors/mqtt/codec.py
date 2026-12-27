"""MQTT 3.1.1 packet codec, subscriber subset. The ENCODER can build only CONNECT, SUBSCRIBE, PUBACK, PINGREQ and DISCONNECT: there is no
PUBLISH, UNSUBSCRIBE-with-write or any other encoder, so this adapter cannot publish (a contract test checks it). Decoding is bounded."""
from __future__ import annotations

from dataclasses import dataclass

MAX_PACKET = 262_144          # bytes of remaining length accepted from a broker
MAX_TOPIC = 256
CONNECT, CONNACK, PUBLISH, PUBACK, SUBSCRIBE, SUBACK, PINGREQ, PINGRESP, DISCONNECT = 1, 2, 3, 4, 8, 9, 12, 13, 14


class MqttDecodeError(ValueError):
    pass


def _remaining(length: int) -> bytes:
    out = bytearray()
    while True:
        digit, length = length % 128, length // 128
        out.append(digit | (0x80 if length else 0))
        if not length:
            return bytes(out)


def _text(value: str) -> bytes:
    raw = value.encode("utf-8")
    if len(raw) > 65535:
        raise ValueError("string too long")
    return len(raw).to_bytes(2, "big") + raw


def valid_topic_filter(text: str, limit: int = MAX_TOPIC) -> bool:
    if not text or len(text.encode("utf-8", "replace")) > limit or "\x00" in text:
        return False
    levels = text.split("/")
    for i, level in enumerate(levels):
        if "#" in level and (level != "#" or i != len(levels) - 1):
            return False
        if "+" in level and level != "+":
            return False
    return True


def valid_topic_name(text: str, limit: int = MAX_TOPIC) -> bool:
    return valid_topic_filter(text, limit) and "#" not in text and "+" not in text


def encode_connect(client_id: str, username: str, password: str, keepalive: int = 30) -> bytes:
    if not 1 <= len(client_id) <= 64 or not 1 <= keepalive <= 600 or not username or not password:
        raise ValueError("client id, keepalive, username and password are required and bounded")
    body = (_text("MQTT") + bytes([4, 0x02 | 0x80 | 0x40]) + keepalive.to_bytes(2, "big")
            + _text(client_id) + _text(username) + _text(password))
    return bytes([CONNECT << 4]) + _remaining(len(body)) + body


def encode_subscribe(packet_id: int, topics: tuple[str, ...]) -> bytes:
    if not 1 <= packet_id <= 65535 or not topics:
        raise ValueError("packet id and at least one topic are required")
    body = packet_id.to_bytes(2, "big") + b"".join(_text(t) + b"\x00" for t in topics)      # requested QoS 0 for every filter
    return bytes([(SUBSCRIBE << 4) | 0x02]) + _remaining(len(body)) + body


def encode_puback(packet_id: int) -> bytes:
    return bytes([PUBACK << 4, 2]) + packet_id.to_bytes(2, "big")


PINGREQ_PACKET = bytes([PINGREQ << 4, 0])
DISCONNECT_PACKET = bytes([DISCONNECT << 4, 0])


@dataclass(frozen=True)
class Publish:
    topic: str
    payload: bytes
    qos: int
    retain: bool
    packet_id: int | None


def split_packet(buffer: bytes) -> tuple[int, int, bytes, int] | None:
    """(type, flags, body, bytes consumed) for the first complete packet in ``buffer``, or None when more bytes are needed."""
    if len(buffer) < 2:
        return None
    length, shift, i = 0, 0, 1
    while True:
        if i >= len(buffer):
            return None
        digit = buffer[i]
        length |= (digit & 0x7F) << shift
        i += 1
        if not digit & 0x80:
            break
        shift += 7
        if shift > 21:
            raise MqttDecodeError("malformed remaining length")
    if length > MAX_PACKET:
        raise MqttDecodeError("packet too large")
    if len(buffer) < i + length:
        return None
    return buffer[0] >> 4, buffer[0] & 0x0F, buffer[i:i + length], i + length


def decode_connack(body: bytes) -> tuple[bool, int]:
    if len(body) != 2 or body[0] > 1:
        raise MqttDecodeError("malformed CONNACK")
    return bool(body[0]), body[1]


def decode_suback(body: bytes) -> tuple[int, tuple[int, ...]]:
    if len(body) < 3:
        raise MqttDecodeError("malformed SUBACK")
    return int.from_bytes(body[:2], "big"), tuple(body[2:])


def decode_publish(flags: int, body: bytes, max_topic: int = MAX_TOPIC) -> Publish:
    qos, retain = (flags >> 1) & 0x03, bool(flags & 1)
    if qos == 3 or len(body) < 2:
        raise MqttDecodeError("malformed PUBLISH")
    n = int.from_bytes(body[:2], "big")
    if len(body) < 2 + n:
        raise MqttDecodeError("malformed PUBLISH")
    try:
        topic = body[2:2 + n].decode("utf-8")
    except UnicodeDecodeError:
        raise MqttDecodeError("topic is not UTF-8") from None
    if not valid_topic_name(topic, max_topic):
        raise MqttDecodeError("invalid topic name")
    rest, packet_id = body[2 + n:], None
    if qos:
        if len(rest) < 2:
            raise MqttDecodeError("malformed PUBLISH")
        packet_id, rest = int.from_bytes(rest[:2], "big"), rest[2:]
    return Publish(topic, bytes(rest), qos, retain, packet_id)
