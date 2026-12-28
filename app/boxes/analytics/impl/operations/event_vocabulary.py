"""Documented translation between the two event vocabularies (ADR-0001 D-14).

Migration 014 (``event_types``, lowercase names, ``event_class`` ACTIVITY | FAULT_OPEN | FAULT_CLOSE | HEARTBEAT |
STATE_REPORT) is the authority for analytics. The alert engine keeps its own catalogue
(``integrity_rules.EVENT_CATALOG``: UPPERCASE names, FAULT | STATE_OPEN | STATE_CLOSE | ...), reached through
``app.boxes.db.api.EVENT_MAP``. Neither is changed here. This table only states how they correspond, and
``tests/unit/test_event_vocabulary_translation.py`` fails if either side drifts.

Entry: 014 name -> (014 event_class, engine event type or None, engine class or None).
``None`` means the alert engine does not read that type (it is absent from ``app.boxes.db.api.EVENT_MAP``).
"""
from __future__ import annotations

VOCABULARY_TRANSLATION: dict[str, tuple[str, str | None, str | None]] = {
    "door_forced":          ("ACTIVITY",   "DOOR_FORCED",    "FAULT"),
    "door_held_open":       ("ACTIVITY",   "DOOR_HELD_OPEN", "FAULT"),
    "access_denied":        ("ACTIVITY",   "ACCESS_DENIED",  "ACTIVITY"),
    "link_down":            ("FAULT_OPEN",  "LINK_DOWN",      "STATE_OPEN"),
    "link_up":              ("FAULT_CLOSE", "LINK_UP",        "STATE_CLOSE"),
    "camera_offline":       ("FAULT_OPEN",  "CAMERA_OFFLINE", "STATE_OPEN"),
    "camera_online":        ("FAULT_CLOSE", "CAMERA_ONLINE",  "STATE_CLOSE"),
    "fire_alarm_triggered": ("FAULT_OPEN",  "SMOKE_DETECTED", "STATE_OPEN"),
    "alarm_cleared":        ("FAULT_CLOSE", "ALARM_RESET",    "STATE_CLOSE"),
    "hvac_fault":           ("FAULT_OPEN",  None, None),
    "hvac_recovered":       ("FAULT_CLOSE", None, None),
    "heartbeat":            ("HEARTBEAT",   None, None),
    "door_opened":          ("ACTIVITY",    None, None),
    "access_granted":       ("ACTIVITY",   "ACCESS_GRANTED", "ACTIVITY"),
}

# 014 class -> engine class, for every type the engine reads, except DIVERGENT_CLASSES.
CLASS_TRANSLATION: dict[str, str] = {
    "ACTIVITY": "ACTIVITY", "FAULT_OPEN": "STATE_OPEN", "FAULT_CLOSE": "STATE_CLOSE", "HEARTBEAT": "HEARTBEAT",
}

# The only deliberate disagreement: the engine calls these FAULT, 014 calls them ACTIVITY. Analytics follows 014
# (a forced or held door is an activity report, not an outage; ADR D-01). The engine catalogue is not changed.
DIVERGENT_CLASSES: frozenset[str] = frozenset({"door_forced", "door_held_open"})
