"""MQTT connector: lifecycle (connect test, health), current-value reads of the exact topics of an approved mapping, and discovery of the
topic names under the installer's ``topic_layout``. Read-only.

Ids: point ``mqtt:<topic>`` (an exact topic name; wildcards are never point ids). Counting (units differ: ``no_message`` counts POINTS, the rest count MESSAGES; each received message is counted exactly once as delivered, superseded or
unsolicited). Honesty rules: the publisher's timestamp is the only
sample time (a payload with none, or one in the future beyond the allowed skew, yields no reading and is counted); a silent topic is
counted as ``no_message``, never filled from an earlier read; the state token is passed to the engine, which maps it via the mapping.
Discovery can never claim a complete listing (a quiet topic cannot be seen), so every page says ``complete=False``.
"""
from __future__ import annotations

import logging
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from connectors.engine.telemetry import SourceReading
from connectors.sdk import (ConnectionTest, ConnectorFailure, ConnectorHealth, ConnectorManifest, ErrorCategory, ExternalPoint, Page,
                            TelemetryReading, load_manifest)
from connectors.sdk.inventory_v13 import LabelledNode

from .client import MqttClient
from .codec import valid_topic_name
from .config import MqttConfig
from .discovery import PREFIX, build_tree
from .payload import PayloadError, parse_payload
from .transport import TcpTransport, Transport

log = logging.getLogger("anzma.connectors.mqtt")
MANIFEST = load_manifest(Path(__file__).with_name("manifest.json"))
MAX_POINTS = 1000
MAX_FUTURE_SKEW = timedelta(minutes=5)
MAX_DISCOVER_TOPICS = 50_000


def point_id(topic: str) -> str:
    return PREFIX + topic


def parse_point_id(text: str) -> str:
    if not isinstance(text, str) or not text.startswith(PREFIX) or not valid_topic_name(text[len(PREFIX):]):
        raise ValueError("not an MQTT point id")
    return text[len(PREFIX):]


@dataclass
class ReadResult:
    readings: list[SourceReading] = field(default_factory=list)
    failed: Counter = field(default_factory=Counter)     # problems: reason -> points (no_message) or messages (the others)
    notes: Counter = field(default_factory=Counter)      # informational, not problems: superseded_messages, unsolicited_messages
    truncated: bool = False


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


class MqttConnector:
    manifest: ConnectorManifest = MANIFEST

    def __init__(self, config: MqttConfig, password: str, transport_factory: Callable[[], Transport] | None = None):
        self._config = config
        factory = transport_factory or (lambda: TcpTransport(config.host, config.port, tls=config.tls, ca_file=config.ca_file))
        self._client = MqttClient(factory, config.username, password, client_id=config.client_id, timeout=config.timeout,
                                  listen_seconds=config.listen_seconds, max_messages=config.max_messages, keepalive=config.keepalive)
        self._last_ok: str | None = None
        self._tree: tuple[tuple[LabelledNode, ...], dict[str, tuple[ExternalPoint, ...]]] | None = None

    def __repr__(self) -> str:
        return "MqttConnector(...)"

    def close(self) -> None:
        """Sessions are opened and closed per call; nothing is held between polls."""

    # -- lifecycle ---------------------------------------------------------------------------------------------------------------
    def test_connection(self) -> ConnectionTest:
        started, checked_at = time.monotonic(), _now()
        try:
            self._client.ping()
        except ConnectorFailure as exc:
            ms = int((time.monotonic() - started) * 1000)
            return ConnectionTest(False, checked_at, self.manifest.capabilities, ms, exc.category.value, exc.message)
        self._last_ok = checked_at
        return ConnectionTest(True, checked_at, self.manifest.capabilities, int((time.monotonic() - started) * 1000))

    def health(self) -> ConnectorHealth:
        started, checked_at = time.monotonic(), _now()
        try:
            self._client.ping()
        except ConnectorFailure as exc:
            ms = int((time.monotonic() - started) * 1000)
            return ConnectorHealth("DISCONNECTED", checked_at, self._last_ok, checked_at, exc.category.value, exc.message, ms)
        self._last_ok = checked_at
        return ConnectorHealth("CONNECTED", checked_at, checked_at, None, None, None, int((time.monotonic() - started) * 1000))

    # -- discovery ---------------------------------------------------------------------------------------------------------------
    def discover_nodes(self, *, cursor: str | None = None, limit: int = 100) -> Page[LabelledNode]:
        """The first page listens for ``discover_seconds``; later pages come from that listing."""
        if cursor is None:
            self._tree = None
            self._tree = self._walk()
        return self._page(self._listed()[0], cursor, limit)

    def discover_points(self, asset_external_id: str, *, cursor: str | None = None, limit: int = 100) -> Page[ExternalPoint]:
        return self._page(self._listed()[1].get(asset_external_id, ()), cursor, limit)

    def _walk(self):
        layout = self._config.topic_layout
        if layout is None:
            raise ConnectorFailure(ErrorCategory.UNSUPPORTED_CAPABILITY, "topic_layout is not set for this instance")
        got = self._client.list_topics(layout.filter, self._config.discover_seconds, lambda t: layout.segments(t) is not None,
                                       MAX_DISCOVER_TOPICS)
        if got.refused:
            raise ConnectorFailure(ErrorCategory.AUTHORIZATION, "the broker refused the discovery subscription")
        if got.truncated:
            log.warning("discovery reached the topic limit of %d; further topics are not listed", MAX_DISCOVER_TOPICS)
        self._last_ok = _now()
        return build_tree(layout, got.messages)

    def _listed(self):
        if self._tree is None:
            raise ConnectorFailure(ErrorCategory.UNCLASSIFIED, "list the nodes first", retryable=False)
        return self._tree

    @staticmethod
    def _page(items: tuple, cursor: str | None, limit: int) -> Page:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1000 or not (cursor is None or cursor.isdecimal()):
            raise ConnectorFailure(ErrorCategory.UNCLASSIFIED, "invalid cursor or limit", retryable=False)
        start = int(cursor or 0)
        end = start + limit
        return Page(items[start:end], str(end) if end < len(items) else None, False)

    # -- telemetry ---------------------------------------------------------------------------------------------------------------
    def read_points(self, point_ids: tuple[str, ...], now: datetime | None = None) -> ReadResult:
        """Listen for the exact topics behind ``point_ids`` and return one reading per topic that delivered a usable payload."""
        if len(point_ids) > MAX_POINTS:
            raise ConnectorFailure(ErrorCategory.UNCLASSIFIED, f"at most {MAX_POINTS} points per read", retryable=False)
        now = now or datetime.now(timezone.utc)
        result, topics = ReadResult(), {}
        for pid in point_ids:
            try:
                topics[parse_point_id(pid)] = pid
            except ValueError:
                result.failed["invalid_point_id"] += 1
        if not topics:
            return result
        got = self._client.collect(tuple(sorted(topics)))
        result.truncated = got.truncated
        result.failed["subscription_refused"] += len(got.refused)
        if got.superseded:
            result.notes["superseded_messages"] = got.superseded          # earlier messages of a topic replaced by its latest in this window
        if got.ignored:
            result.notes["unsolicited_messages"] = got.ignored            # messages for topics we did not subscribe to, dropped
        if got.partial_at_deadline:
            result.failed["partial_message_at_deadline"] += 1             # one packet was cut off by the end of the window
        for topic, pid in sorted(topics.items()):
            msg = got.messages.get(topic)
            if msg is None:
                if topic not in got.refused:
                    result.failed["no_message"] += 1
                continue
            try:
                value, moment, state = parse_payload(msg.payload)
            except PayloadError as exc:
                result.failed[exc.reason] += 1
                continue
            if moment is not None and moment.tzinfo is not None and moment.astimezone(timezone.utc) > now + MAX_FUTURE_SKEW:
                result.failed["timestamp_in_future"] += 1
                continue
            result.readings.append(SourceReading(pid, value, state, moment))
        if not result.failed["subscription_refused"]:
            del result.failed["subscription_refused"]
        self._last_ok = _now()
        return result

    def read_current(self, point_external_ids: tuple[str, ...]) -> tuple[TelemetryReading, ...]:
        """SDK view: one TelemetryReading per topic with a numeric value AND a zoned publisher timestamp. Quality is UNKNOWN: MQTT has none."""
        result = self.read_points(tuple(point_external_ids))
        out = []
        for r in result.readings:
            m = r.sample_time
            if m is None or m.tzinfo is None or isinstance(r.value, bool) or not isinstance(r.value, (int, float)):
                continue
            out.append(TelemetryReading(r.point_id, m.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"), r.value))
        return tuple(out)
