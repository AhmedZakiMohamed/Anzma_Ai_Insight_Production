"""Approved E1/A6 building-schedule defaults used when nullable E2 fields are absent."""
from datetime import datetime, time
from zoneinfo import ZoneInfo

BUILDING_TIMEZONE = "Etc/GMT-2"
WORK_START_LOCAL = time(8, 0)
WORK_END_LOCAL = time(18, 0)
NON_WORKING_WEEKDAYS: tuple[int, ...] = ()


def building_time(ts: datetime, building: dict | None) -> tuple[datetime, bool]:
    """``ts`` in the building's time zone, and whether that is inside its working hours. ``building`` holds timezone,
    work_start_local, work_end_local and non_working_weekdays; a missing value (or an unknown zone) takes the default."""
    building = building or {}
    try:
        local = ts.astimezone(ZoneInfo(building.get("timezone") or BUILDING_TIMEZONE))
    except (KeyError, ValueError):
        local = ts.astimezone(ZoneInfo(BUILDING_TIMEZONE))
    closed = building.get("non_working_weekdays")
    working = (local.isoweekday() not in (NON_WORKING_WEEKDAYS if closed is None else closed)
               and (building.get("work_start_local") or WORK_START_LOCAL) <= local.time()
               < (building.get("work_end_local") or WORK_END_LOCAL))
    return local, working
