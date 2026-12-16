"""BACnet/IP Site Mapping: the shared engine mapping bound to the BACnet policy. Telemetry points only: this adapter reads no events, so a
mapping that lists alarm sources is refused (nothing in it could ever be used, and silence would hide that)."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from connectors.engine import mapping as _engine
from connectors.engine.mapping import SiteMapping

FORMAT = "bacnet-ip-site-mapping/1"
POLICY = _engine.MappingPolicy(format_name=FORMAT)


def parse_mapping(doc: Any) -> SiteMapping:
    mapping = _engine.parse_mapping(doc, POLICY)
    if mapping.alarm_sources:
        raise _engine.MappingError("alarm_sources are not supported by the BACnet/IP adapter (it reads no events)")
    return mapping


def load_mapping(path: Path) -> SiteMapping:
    mapping = _engine.load_mapping(path, POLICY)
    if mapping.alarm_sources:
        raise _engine.MappingError("alarm_sources are not supported by the BACnet/IP adapter (it reads no events)")
    return mapping
