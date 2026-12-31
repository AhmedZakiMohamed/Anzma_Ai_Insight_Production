"""Device problems (docs/plans/specs/device-health/DESIGN.md): which devices are down or keep dropping, worked out from the
stored connect / disconnect events on every read, with the outage rules of ``tools/devices_offline_frequency.py``. The only
stored state is the review table. ``authz``: the signed-in user's Authorization (None only with sign-in switched off)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.boxes.analytics.errors import DeviceError
from app.boxes.analytics.impl.tools.devices_offline_frequency import analyse_events
from app.boxes.db import api as da

LONG_OUTAGE = timedelta(days=7)
UNSTABLE_WINDOW, UNSTABLE_DROPS = timedelta(days=7), 3
SILENT_AFTER = timedelta(hours=24)
ENGINEERS = {"CCTV": "CCTV engineer", "NETWORKING": "Network engineer", "ACCESS_CONTROL": "Access control engineer",
             "HVAC": "HVAC engineer", "FIRE_ALARM": "Fire alarm engineer"}
_EPOCH = datetime.min.replace(tzinfo=timezone.utc)


def _iso(value: datetime | None) -> str | None:
    return value and value.astimezone(timezone.utc).isoformat()


def _assets(cur, authz, asset_id: int | None = None) -> list[dict]:
    return [a for a in da.device_asset_rows(cur, asset_id)
            if authz is None or authz.allows_scope(a["building_id"], a["system_code"])]


def _asset(cur, authz, asset_id: int) -> dict:
    """A device outside the caller's scope reads exactly like one that does not exist."""
    found = _assets(cur, authz, asset_id)
    if not found:
        raise DeviceError(404, "DEVICE_NOT_FOUND", "The device does not exist.")
    return found[0]


def _outages(cur, ids: list[int]) -> dict[int, list[tuple[datetime, datetime | None]]]:
    """asset_id -> every source's outages (start, end or None), oldest first."""
    found: dict[int, list] = {}
    for dev in analyse_events(da.device_event_rows(cur, ids) if ids else [], _EPOCH):
        found.setdefault(dev.key[0], []).extend((s.start, s.end) for s in dev.sessions)
    return {asset_id: sorted(sessions, key=lambda s: s[0]) for asset_id, sessions in found.items()}


def _merge(outages: list) -> list:
    """Two sources reporting one outage count once."""
    merged: list = []
    for start, end in outages:
        if merged and (merged[-1][1] is None or start < merged[-1][1]):
            last_start, last_end = merged[-1]
            merged[-1] = (last_start, None if last_end is None or end is None else max(last_end, end))
        else:
            merged.append((start, end))
    return merged


def _by_asset(rows: list[dict]) -> dict[int, list[dict]]:
    out: dict[int, list] = {}
    for row in rows:
        out.setdefault(row["asset_id"], []).append(row)
    return out


def _current(outages: list, reviews: list[dict]) -> list:
    """The outages that started after the device was last solved or removed. A linked ticket that was confirmed counts as
    solved at that moment. A "solved" that turns out to be during an outage (the event arrived late) does not count.
    The cut is applied per source before merging, so one source's never-ending outage cannot hide later drops."""
    cut = _EPOCH
    for r in reviews:
        at = r["created_at"]
        if r["action"] == "ticket":
            at = r["ticket_validated_at"] if r["ticket_status"] == "resolved" else None
            if at is None:
                continue
        if r["action"] != "removed" and any(start <= at and (end is None or end > at) for start, end in outages):
            continue
        cut = max(cut, at)
    return _merge([o for o in outages if o[0] > cut])


def _row(asset: dict) -> dict:
    return {**{k: asset[k] for k in ("asset_id", "asset_code", "asset_name", "building_code", "system_code")},
            "engineer": ENGINEERS.get(asset["system_code"])}


def _problem(asset: dict, outages: list, now: datetime) -> dict:
    start, end = outages[-1]
    down = end is None
    starts = [s for s, _ in outages]
    # flagged once, stays flagged: any 3 within a week since the last solve / removal
    unstable = any(b - a <= UNSTABLE_WINDOW for a, b in zip(starts, starts[UNSTABLE_DROPS - 1:]))
    advice = "replace" if down and now - start >= LONG_OUTAGE else "repair" if unstable else None
    return {**_row(asset), "state": "disconnected" if down else "back_online", "down_since": _iso(start) if down else None,
            "last_disconnected_at": _iso(start), "reconnected_at": _iso(end), "disconnections": len(outages), "advice": advice}


def device_problems(cur, authz, *, view: str = "problems", building: str | None = None, system: str | None = None,
                    days: int | None = None, limit: int = 100, offset: int = 0, visible_tickets=None,
                    now: datetime | None = None) -> dict:
    """``view``: "problems" or "silent" (no data for 24 hours; its state is unknown, so it is never called disconnected).
    ``days``: only devices with an outage in the last N days; a device still disconnected always shows.
    ``visible_tickets(ids)``: the tickets among ``ids`` the caller may see."""
    now = now or datetime.now(timezone.utc)
    scoped = _assets(cur, authz)
    assets = [a for a in scoped if building in (None, a["building_code"]) and system in (None, a["system_code"])]
    ids = [a["asset_id"] for a in assets]
    outages = _outages(cur, ids)
    reviews = _by_asset(da.device_review_rows(cur, ids) if ids else [])
    items = []
    if view == "silent":
        connected = [i for i in ids if all(end is not None for _, end in outages.get(i, []))]
        last = {r["asset_id"]: r["last_data_at"] for r in (da.device_last_data_rows(cur, connected) if connected else [])}
        items = [{**_row(a), "last_data_at": _iso(last[a["asset_id"]])} for a in assets
                 if last.get(a["asset_id"]) is not None and now - last[a["asset_id"]] >= SILENT_AFTER]
        items.sort(key=lambda r: r["last_data_at"])
    else:
        since = now - timedelta(days=days) if days else _EPOCH
        for asset in assets:
            current = _current(outages.get(asset["asset_id"], []), reviews.get(asset["asset_id"], []))
            if current and (current[-1][1] is None or current[-1][1] >= since):
                items.append(_problem(asset, current, now))
        # disconnected first, the longest down on top; then the most recently dropped
        items.sort(key=lambda r: r["last_disconnected_at"], reverse=True)
        items.sort(key=lambda r: r["down_since"] or "~")
    page = items[offset:offset + limit]
    linked = {r["asset_id"]: [x["ticket_id"] for x in reviews.get(r["asset_id"], []) if x["action"] == "ticket"] for r in page}
    wanted = [t for found in linked.values() for t in found]
    tickets = {t["id"]: t for t in (visible_tickets(wanted) if visible_tickets and wanted else [])}
    for row in page:
        newest = next((tickets[t] for t in reversed(linked[row["asset_id"]]) if t in tickets), None)
        row["ticket"] = newest and {k: newest[k] for k in ("id", "number", "status")}
    return {"items": page, "total": len(items),
            "buildings": sorted({a["building_code"] for a in scoped}), "systems": sorted({a["system_code"] for a in scoped})}


def device_history(cur, authz, asset_id: int, *, ticket_ids) -> dict:
    """All the device's outages since monitoring started, its reviews and the earlier fixes from its tickets. ``ticket_ids(ids)``: the visible
    tickets among the linked ids and the incident tickets that name the device."""
    asset = _asset(cur, authz, asset_id)
    reviews = da.device_review_rows(cur, [asset_id])
    outages = [{"start": _iso(s), "end": _iso(e)} for s, e in reversed(_merge(_outages(cur, [asset_id]).get(asset_id, [])))]
    return {**_row(asset), "outages": outages,
            "reviews": [{"action": r["action"], "reason": r["reason"], "by": r["user_name"], "at": _iso(r["created_at"])}
                        for r in reversed(reviews) if r["action"] != "ticket"],
            "tickets": ticket_ids([r["ticket_id"] for r in reviews if r["action"] == "ticket"])}


def review_device(cur, authz, asset_id: int, action: str, reason: str, user_id: int, *, now: datetime | None = None) -> None:
    """``action``: solved (refused while disconnected) or removed (needs a reason)."""
    reason = reason.strip()
    if action not in ("solved", "removed") or len(reason) > 2000 or "\x00" in reason:
        raise DeviceError(422, "DEVICE_INVALID", "Choose solved or removed; the reason takes 2000 characters.")
    if action == "removed" and not reason:
        raise DeviceError(422, "DEVICE_REASON_REQUIRED", "Removing a device needs a reason.")
    _asset(cur, authz, asset_id)
    da.lock_device(cur, asset_id)
    current = _current(_outages(cur, [asset_id]).get(asset_id, []), da.device_review_rows(cur, [asset_id]))
    if not current:
        raise DeviceError(409, "DEVICE_NOT_LISTED", "This device is not on the list.")
    if action == "solved" and current[-1][1] is None:
        raise DeviceError(409, "DEVICE_STILL_DISCONNECTED", "The device is still disconnected.")
    da.insert_device_review(cur, asset_id, action, reason, None, user_id)


def device_for_ticket(cur, authz, asset_id: int) -> dict:
    """The device a new ticket is about; refused while it already has an unresolved one. Holds the device's lock."""
    asset = _asset(cur, authz, asset_id)
    da.lock_device(cur, asset_id)
    if any(r["action"] == "ticket" and r["ticket_status"] != "resolved" for r in da.device_review_rows(cur, [asset_id])):
        raise DeviceError(409, "DEVICE_HAS_TICKET", "This device already has an open ticket.")
    return asset


def link_device_ticket(cur, asset_id: int, ticket_id: int, user_id: int) -> None:
    da.insert_device_review(cur, asset_id, "ticket", "", ticket_id, user_id)
