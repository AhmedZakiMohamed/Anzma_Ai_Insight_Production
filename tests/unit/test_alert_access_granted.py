"""A granted badge entry is door activity: it must reach the alert rules, like a refused one."""
import unittest
from datetime import datetime, time, timezone

from app.boxes.alerts.impl.alert_engine import rule_cctv
from app.boxes.db.impl.alert_rows import load_context

NIGHT = datetime(2026, 12, 1, 23, 0, tzinfo=timezone.utc)   # a Tuesday, outside working hours


def _asset(asset_id, system):
    return {"asset_id": asset_id, "name": f"{system} {asset_id}", "asset_code": f"A{asset_id}", "system": system,
            "location_id": 1, "zone": "Lobby", "timezone": "UTC", "work_start_local": time(8),
            "work_end_local": time(18), "non_working_weekdays": [5, 6]}


def _event(event_id, asset_id, minute, name):
    return {"event_id": event_id, "asset_id": asset_id, "ts": NIGHT.replace(minute=minute), "type": name,
            "severity": "info", "details": {"badge": "B1"}}


class _Cursor:
    def __init__(self, *results):
        self._results = list(results)

    def execute(self, sql, params=None):
        self._rows = self._results.pop(0)

    def fetchall(self):
        return self._rows


class GrantedEntryReachesTheRules(unittest.TestCase):
    def test_night_time_granted_entry_while_camera_offline_raises_the_blind_spot_alert(self):
        cur = _Cursor([_asset(1, "CCTV"), _asset(2, "ACCESS_CONTROL")],
                      [_event(1, 1, 0, "camera_offline"), _event(2, 2, 10, "access_granted"),
                       _event(3, 1, 30, "camera_online")],
                      [])
        alerts = rule_cctv(load_context(cur, NIGHT.replace(minute=59)))
        self.assertIn("SEC_BLIND_SPOT_ACCESS", [a["rule_id"] for a in alerts])


if __name__ == "__main__":
    unittest.main()
