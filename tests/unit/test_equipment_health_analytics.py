from __future__ import annotations

import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

from app.boxes.config.api import SYSTEM_CODES
from app.boxes.identity.impl.rbac import Authorization, Scope
from app.boxes.db.api import EquipmentHealthData
from app.boxes.analytics.impl.use_case import (AnalyticsAuthorizationError, AnalyticsBuildingNotFound,
                                             AnalyticsDataUnavailable, AnalyticsUseCase)


def health_row(**overrides):
    row = {
        "asset_id": 1, "name": "AHU-1", "system": "HVAC", "building": "North Building", "floor": 1,
        "zone": "North", "events": 2, "faults": 0, "warnings": 0, "criticals": 0,
        "active_criticals": 0, "active_warning_alerts": 0, "heartbeats": 1, "telemetry": 2,
        "reports": True, "last_seen": datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc),
    }
    row.update(overrides)
    return row


class EquipmentHealthAnalyticsTests(unittest.TestCase):
    def setUp(self):
        self.first = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
        self.last = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
        self.data = EquipmentHealthData(self.first, self.last, datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc),
                                        datetime(2026, 12, 3, 12, 0, 1, tzinfo=timezone.utc), True, [])
        self.use_case = AnalyticsUseCase(lambda: self.fail("A_DB owns the equipment-health connection"))

    def test_deployment_token_preserves_all_buildings_and_systems(self):
        with patch("app.boxes.analytics.impl.use_case.database_api.get_equipment_health_data",
                   return_value=self.data) as get_data:
            result = self.use_case.equipment_health(24)

        self.assertEqual(result["start"], self.data.start)
        self.assertEqual(result["last"], self.last)
        self.assertEqual(result["items"], [])
        self.assertEqual(get_data.call_args.kwargs["system_codes"], tuple(SYSTEM_CODES))
        self.assertIsNone(get_data.call_args.kwargs["building_code"])

    def test_managed_user_must_select_building_before_database_access(self):
        authz = Authorization(7, "u@example.test", frozenset({"dashboard.view"}), (Scope(11, "CCTV"),))
        with patch("app.boxes.analytics.impl.use_case.database_api.get_equipment_health_data") as get_data:
            with self.assertRaises(AnalyticsAuthorizationError) as caught:
                self.use_case.equipment_health(24, authorization=authz)
        self.assertEqual(caught.exception.code, "BUILDING_SCOPE_REQUIRED")
        get_data.assert_not_called()

    def test_managed_user_cannot_request_an_ungranted_system(self):
        authz = Authorization(7, "u@example.test", frozenset({"dashboard.view"}), (Scope(11, "CCTV"),))
        with patch("app.boxes.analytics.impl.use_case.database_api.get_building_id", return_value=11),                 patch("app.boxes.analytics.impl.use_case.database_api.get_equipment_health_data") as get_data:
            with self.assertRaises(AnalyticsAuthorizationError) as caught:
                self.use_case.equipment_health(24, system_code="HVAC", building_code="BLDG-1",
                                                authorization=authz)
        self.assertEqual(caught.exception.code, "ANALYSIS_SCOPE_DENIED")
        get_data.assert_not_called()

    def test_status_rules_have_one_owner_in_analytics(self):
        rows = [
            health_row(asset_id=1, name="Critical", active_criticals=1),
            health_row(asset_id=2, name="Active warning", active_warning_alerts=1),
            health_row(asset_id=3, name="No recent data", reports=True, telemetry=0, heartbeats=0),
            health_row(asset_id=4, name="Warning event", warnings=2),
            health_row(asset_id=5, name="Unknown", reports=False),
            health_row(asset_id=6, name="Normal"),
        ]
        data = EquipmentHealthData(self.first, self.last, self.data.start, self.data.end, True, rows)
        with patch("app.boxes.analytics.impl.use_case.database_api.get_equipment_health_data", return_value=data):
            result = self.use_case.equipment_health(24, system_code="HVAC")
        self.assertEqual([item["status"] for item in result["items"]],
                         ["CRITICAL", "WARNING", "WARNING", "WARNING", "UNKNOWN", "OK"])

    def test_unknown_building_and_missing_data_are_distinct(self):
        with patch("app.boxes.analytics.impl.use_case.database_api.get_equipment_health_data",
                   return_value=EquipmentHealthData(self.first, self.last, None, None, False, [])):
            with self.assertRaises(AnalyticsBuildingNotFound):
                self.use_case.equipment_health(24, building_code="MISSING")
        with patch("app.boxes.analytics.impl.use_case.database_api.get_equipment_health_data",
                   return_value=EquipmentHealthData(None, None, None, None, True, [])):
            with self.assertRaises(AnalyticsDataUnavailable):
                self.use_case.equipment_health(24)


if __name__ == "__main__":
    unittest.main()
