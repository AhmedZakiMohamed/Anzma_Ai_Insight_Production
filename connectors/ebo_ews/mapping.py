"""EBO EWS Site Mapping: a thin binding of the shared engine mapping (``connectors.engine.mapping``) to the EBO policy.

All mapping behaviour (approval digest, origin isolation, exact-id lookups, unit conversions, inventory cross-checks) lives in the
engine and is identical for every adapter. This module only fixes what is EBO-specific: the document format name and the event types
EBO never produces (offline / link / camera availability semantics are not established, decision 3). Public names and signatures are
unchanged for existing callers.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from connectors.engine import mapping as _engine
# Everything the old module exposed except the two policy-bound loaders, which are redefined below.
from connectors.engine.mapping import *  # noqa: F401,F403
from connectors.engine.mapping import (  # noqa: F401  (names that `import *` skips)
    EVIDENCE_ORIGINS, MappingPolicy, PointMapper)
from connectors.engine.units import CONVERSIONS, METRIC_UNITS, finite  # noqa: F401

FORMAT = "ebo-ews-site-mapping/1"
# Event types never produced for EBO (decision 3): offline/availability semantics are not established.
DENIED_EVENT_TYPES = frozenset({"offline_start", "offline_end", "link_down", "link_up", "camera_offline", "camera_online"})

POLICY = MappingPolicy(
    format_name=FORMAT, denied_event_types=DENIED_EVENT_TYPES,
    denied_message="offline/link/camera availability event types are not supported for EBO")


def parse_mapping(doc: Any) -> SiteMapping:
    return _engine.parse_mapping(doc, POLICY)


def load_mapping(path: Path) -> SiteMapping:
    return _engine.load_mapping(path, POLICY)
