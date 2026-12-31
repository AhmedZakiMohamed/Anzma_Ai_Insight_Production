"""Device problems (docs/plans/specs/device-health/DESIGN.md): the listing, review and history rules. The DB reads are faked."""
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from app.boxes.analytics import api as analytics
from app.boxes.db import api as da
from app.boxes.identity import api as identity

NOW = datetime(2026, 12, 31, 12, tzinfo=timezone.utc)


def ago(**kw):
    return NOW - timedelta(**kw)


def asset(asset_id, system="CCTV", building="B1"):
    return {"asset_id": asset_id, "asset_code": f"A{asset_id}", "asset_name": f"Device {asset_id}",
            "building_id": 1 if building == "B1" else 2, "building_code": building, "system_code": system}


def event(n, asset_id, ts, down):
    return {"event_id": n, "ts": ts, "event_type": "camera_offline" if down else "camera_online",
            "event_class": "FAULT_OPEN" if down else "FAULT_CLOSE", "source_id": 1, "source_code": "S",
            "source_event_id": str(n), "asset_id": asset_id, "asset_code": f"A{asset_id}",
            "asset_name": f"Device {asset_id}", "system_code": "CCTV"}


def review(asset_id, action, at, reason="", ticket_id=None, status=None, validated=None):
    return {"asset_id": asset_id, "action": action, "created_at": at, "reason": reason, "ticket_id": ticket_id,
            "user_name": "Sara", "ticket_status": status, "ticket_validated_at": validated}


class _Base(unittest.TestCase):
    assets, events, reviews = [asset(1)], [], []

    def setUp(self):
        self.saved = []
        fakes = {
            "device_asset_rows": lambda cur, asset_id=None: [a for a in self.assets if asset_id in (None, a["asset_id"])],
            "device_event_rows": lambda cur, ids: [e for e in self.events if e["asset_id"] in ids],
            "device_review_rows": lambda cur, ids: [r for r in self.reviews if r["asset_id"] in ids],
            "device_last_data_rows": lambda cur, ids: [{"asset_id": i, "last_data_at": self.last_data.get(i)} for i in ids],
            "insert_device_review": lambda cur, *a: self.saved.append(a),
            "lock_device": lambda cur, asset_id: None,
        }
        self.last_data = {}
        for name, fake in fakes.items():
            patcher = mock.patch.object(da, name, fake)
            patcher.start()
            self.addCleanup(patcher.stop)

    def listed(self, **kw):
        kw.setdefault("now", NOW)
        return analytics.device_problems(None, None, **kw)["items"]


class Listing(_Base):
    def test_disconnected_device_is_listed_with_down_since_and_repeated_alarm_is_one_drop(self):
        self.events = [event(1, 1, ago(days=2), True), event(2, 1, ago(days=1), True)]
        [row] = self.listed()
        self.assertEqual((row["state"], row["down_since"], row["disconnections"], row["advice"]),
                         ("disconnected", ago(days=2).isoformat(), 1, None))
        self.assertEqual(row["engineer"], "CCTV engineer")

    def test_seven_days_down_is_a_long_outage(self):
        self.events = [event(1, 1, ago(days=7), True)]
        self.assertEqual(self.listed()[0]["advice"], "replace")

    def test_three_drops_in_seven_days_is_unstable_and_back_online_stays_listed(self):
        self.events = [event(n, 1, ago(hours=30 - n), n % 2 == 1) for n in range(1, 7)]
        [row] = self.listed()
        self.assertEqual((row["state"], row["down_since"], row["disconnections"], row["advice"]),
                         ("back_online", None, 3, "repair"))

    def test_an_end_without_a_start_is_not_listed(self):
        self.events = [event(1, 1, ago(days=1), False)]
        self.assertEqual(self.listed(), [])

    def test_days_narrows_but_never_hides_a_disconnected_device(self):
        self.assets = [asset(1), asset(2)]
        self.events = [event(1, 1, ago(days=60), True), event(2, 2, ago(days=60), True), event(3, 2, ago(days=59), False)]
        self.assertEqual([r["asset_id"] for r in self.listed(days=7)], [1])
        self.assertEqual([r["asset_id"] for r in self.listed()], [1, 2])

    def test_scope_hides_other_buildings_and_systems(self):
        self.assets = [asset(1), asset(2, building="B2"), asset(3, system="HVAC")]
        self.events = [event(i, i, ago(days=1), True) for i in (1, 2, 3)]
        authz = identity.rbac.Authorization(5, "c@example.test", frozenset({"equipment.view"}),
                                            (identity.rbac.Scope(1, "CCTV"),))
        result = analytics.device_problems(None, authz, now=NOW)
        self.assertEqual([r["asset_id"] for r in result["items"]], [1])
        self.assertEqual(result["buildings"], ["B1"])

    def test_silent_is_separate_and_needs_earlier_data(self):
        self.assets = [asset(1), asset(2), asset(3), asset(4)]
        self.events = [event(1, 4, ago(days=3), True)]
        self.last_data = {1: ago(hours=25), 2: ago(hours=1), 4: ago(days=3)}   # 3 never sent anything
        self.assertEqual([r["asset_id"] for r in self.listed(view="silent")], [1])


class Reviews(_Base):
    def test_removed_device_returns_only_after_a_new_disconnection(self):
        self.events = [event(1, 1, ago(days=5), True)]
        self.reviews = [review(1, "removed", ago(days=4), "decommissioned")]
        self.assertEqual(self.listed(), [])
        self.events += [event(2, 1, ago(days=3), False), event(3, 1, ago(days=1), True)]
        self.assertEqual(self.listed()[0]["disconnections"], 1)

    def test_a_ticket_resolved_while_back_online_solves_it(self):
        self.events = [event(1, 1, ago(days=5), True), event(2, 1, ago(days=4), False)]
        self.reviews = [review(1, "ticket", ago(days=5), ticket_id=9, status="resolved", validated=ago(days=3))]
        self.assertEqual(self.listed(), [])

    def test_a_ticket_resolved_while_still_disconnected_does_not(self):
        self.events = [event(1, 1, ago(days=5), True)]
        self.reviews = [review(1, "ticket", ago(days=5), ticket_id=9, status="resolved", validated=ago(days=3))]
        self.assertEqual(len(self.listed()), 1)

    def act(self, action, reason="", authz=None):
        analytics.review_device(None, authz, 1, action, reason, 7, now=NOW)

    def refused(self, code, *args, **kw):
        with self.assertRaises(analytics.DeviceError) as ctx:
            self.act(*args, **kw)
        self.assertEqual(ctx.exception.code, code)
        self.assertEqual(self.saved, [])

    def test_solve_is_refused_while_disconnected_but_remove_is_not(self):
        self.events = [event(1, 1, ago(days=1), True)]
        self.refused("DEVICE_STILL_DISCONNECTED", "solved")
        self.refused("DEVICE_REASON_REQUIRED", "removed", "  ")
        self.act("removed", "gone")
        self.assertEqual(self.saved, [(1, "removed", "gone", None, 7)])

    def test_review_outside_scope_is_not_found(self):
        self.events = [event(1, 1, ago(days=2), True), event(2, 1, ago(days=1), False)]
        authz = identity.rbac.Authorization(5, "c@example.test", frozenset({"tickets.manage"}),
                                            (identity.rbac.Scope(2, None),))
        self.refused("DEVICE_NOT_FOUND", "solved", authz=authz)

    def test_nothing_to_review_on_a_device_that_is_not_listed(self):
        self.refused("DEVICE_NOT_LISTED", "solved")


class History(_Base):
    def test_history_reaches_back_to_the_first_disconnection(self):
        self.events = [event(1, 1, ago(days=1100), True), event(2, 1, ago(days=1099), False),
                       event(3, 1, ago(days=100), True)]
        result = analytics.device_history(None, None, 1, ticket_ids=lambda ids: [])
        self.assertEqual([(o["start"], o["end"]) for o in result["outages"]],
                         [(ago(days=100).isoformat(), None), (ago(days=1100).isoformat(), ago(days=1099).isoformat())])


# ---- cases from the security review ----
def _at(hours: int):
    from datetime import datetime, timedelta, timezone
    return datetime(2026, 12, 1, tzinfo=timezone.utc) + timedelta(hours=hours)


def test_solved_before_a_late_event_arrived_does_not_hide_a_down_device():
    from app.boxes.analytics.impl.device_problems import _current
    down = [(_at(0), None)]
    assert _current(down, [{"action": "solved", "created_at": _at(1)}]) == down


def test_one_sources_endless_outage_cannot_hide_later_drops_after_removal():
    from app.boxes.analytics.impl.device_problems import _current
    outages = [(_at(0), None), (_at(10), _at(11))]
    assert _current(outages, [{"action": "removed", "created_at": _at(5)}]) == [(_at(10), _at(11))]


def test_disconnections_and_repair_advice_do_not_fade_with_time():
    from app.boxes.analytics.impl.device_problems import _problem
    asset = {"asset_id": 1, "asset_code": "A", "asset_name": "A", "building_code": "B", "system_code": "CCTV"}
    old = [(_at(h), _at(h + 1)) for h in (0, 24, 48)]
    row = _problem(asset, old, _at(24 * 365 * 3))
    assert (row["disconnections"], row["advice"]) == (3, "repair")
    spread = [(_at(h), _at(h + 1)) for h in (0, 24 * 30, 24 * 60)]
    assert _problem(asset, spread, _at(24 * 365))["advice"] is None


if __name__ == "__main__":
    unittest.main()
