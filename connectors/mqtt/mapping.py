"""MQTT Site Mapping: the shared engine mapping bound to the MQTT policy. Telemetry points only (this adapter reads no events)."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from connectors.engine import mapping as _engine
from connectors.engine.mapping import SiteMapping

FORMAT = "mqtt-site-mapping/1"
POLICY = _engine.MappingPolicy(format_name=FORMAT)


def _check(mapping: SiteMapping) -> SiteMapping:
    """Everything the adapter will refuse at read time is refused here instead, so an unreadable mapping cannot start and look healthy.
    Messages name the entry NUMBER, never an id."""
    from .connector import MAX_POINTS, parse_point_id        # deferred: connector does not import this module, keep it that way
    if mapping.alarm_sources:
        raise _engine.MappingError("alarm_sources are not supported by the MQTT adapter (it reads no events)")
    if not mapping.points or len(mapping.points) > MAX_POINTS:
        raise _engine.MappingError(f"an MQTT mapping needs 1 to {MAX_POINTS} points")
    for number, point in enumerate(mapping.points, 1):
        try:
            parse_point_id(point.point_external_id)
        except ValueError:
            raise _engine.MappingError(f"point {number}: the id must be 'mqtt:' followed by an exact topic name "
                                       "(no wildcards, no empty levels beyond MQTT rules, at most 256 bytes)") from None
    return mapping


def parse_mapping(doc: Any) -> SiteMapping:
    return _check(_engine.parse_mapping(doc, POLICY))


def load_mapping(path: Path) -> SiteMapping:
    return _check(_engine.load_mapping(path, POLICY))
