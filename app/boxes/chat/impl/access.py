"""What a chat caller may read. ``/chat`` itself needs only ``chat.use``; every operational read ALSO needs the permission
of the platform page that shows the same data, with the data scope that permission was granted with. The result is the
overlap with the chat scope, so it can only narrow what the caller could read, never widen it."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace
from typing import Any

# ChatReads method -> the permissions of the platform feature that shows the same data (all of them are needed)
READ_PERMISSIONS: dict[str, tuple[str, ...]] = {
    "metric_latest": ("equipment.view",),
    "crac_latest_temperature": ("equipment.view",),
    "camera_status": ("equipment.view",),
    "alert_records": ("alerts.view",),
    "latest_high_temp_alert": ("alerts.view",),
    "get_alert": ("alerts.view", "alerts.explain"),   # used for suggested actions, which is the alert explanation feature
    "alert_event_counts": ("dashboard.view",),        # the dashboard's event tiles
    "open_incidents": ("incidents.view",),
    "open_incident_count": ("incidents.view",),
}
# conversation tool -> the same permissions, to offer only tools the caller can actually use
TOOL_PERMISSIONS: dict[str, tuple[str, ...]] = {
    "analyze_after_hours_doors": ("analytics.run",),
    "rank_offline_devices": ("analytics.run",),
    "count_alerts": ("alerts.view",),
    "list_open_incidents": ("incidents.view",),
    "list_offline_cameras": ("equipment.view",),
    "get_latest_reading": ("equipment.view",),
    "get_equipment_status": ("equipment.view",),
    "suggest_alert_actions": ("alerts.view", "alerts.explain"),
    "find_ticket_team": ("tickets.view",),
    "get_ticket_status": ("tickets.view",),
    "get_ticket_advice": ("tickets.view",),
    "prepare_ticket_request": ("tickets.create",),
}


class AccessDenied(Exception):
    """The caller lacks a permission (or a data scope) for this read. Carries nothing about the data."""


def scoped(authorization: Any, permissions: tuple[str, ...]) -> Any:
    """``authorization`` limited to what ``permissions`` allow, or None when the caller may not read at all.
    ``authorization`` None (service token) stays unrestricted, as on the platform routes."""
    if authorization is None:
        return None
    if not all(authorization.allows(p) for p in permissions):
        return None
    scopes = set(authorization.scopes)
    for permission in permissions:
        granted = authorization.for_permissions([permission]).scopes
        scopes = {replace(a, building_id=a.building_id if a.building_id is not None else b.building_id,
                          system_type_code=a.system_type_code or b.system_type_code,
                          **({"building_code": a.building_code or b.building_code} if hasattr(a, "building_code") else {}))
                  for a in scopes for b in granted
                  if (a.building_id is None or b.building_id is None or a.building_id == b.building_id)
                  and (a.system_type_code is None or b.system_type_code is None or a.system_type_code == b.system_type_code)}
    if not scopes:
        return None
    if scopes == set(authorization.scopes):
        return authorization
    return replace(authorization, scopes=tuple(sorted(scopes, key=lambda s: (s.building_id or -1, s.system_type_code or ""))))


def may_read_all(authorization: Any, permissions: tuple[str, ...]) -> bool:
    """For the reads chat cannot narrow to a building or system: the permission must cover everything."""
    if authorization is None:
        return True
    effective = scoped(authorization, permissions)
    return effective is not None and effective.is_unrestricted


class _GuardedReads:
    def __init__(self, reads: Any, authorization: Any):
        self._reads, self._authorization = reads, authorization

    def __getattr__(self, name: str) -> Any:
        needed = READ_PERMISSIONS.get(name)
        if needed is not None and not may_read_all(self._authorization, needed):
            raise AccessDenied(name)
        return getattr(self._reads, name)


@contextmanager
def guarded_reads(analytics: Any, authorization: Any, *, building_code: str | None, allowed_systems):
    with analytics.chat_reads(building_code=building_code, allowed_systems=allowed_systems) as reads:
        yield _GuardedReads(reads, authorization)
