"""G-68/G-69: constants moved to the Config box keep every value and the score fingerprint.
Expected values were computed from `git show HEAD:` of app/domain/alerts/alert_config.py and
app/domain/analytics/equipment_health.py (and ScoringPolicy().fingerprint()) before the move."""
import unittest

from app.boxes.analytics.impl.tools import maintenance_candidates as mc
from app.boxes.config import api as config
from app.boxes.alerts.impl import alert_config

OLD_T = {'hvac_temp_warn': 29.0, 'hvac_temp_crit': 32.0, 'server_temp_warn': 25.0, 'server_temp_crit': 30.0,
         'reading_gap_min': 20, 'bandwidth_warn_pct': 80.0, 'bandwidth_crit_mean_pct': 90.0, 'bandwidth_sustain': 3,
         'packet_loss_warn': 1.0, 'packet_loss_crit_mean': 3.0, 'packet_loss_sustain': 3, 'link_flap_count': 3,
         'link_flap_window_min': 30, 'door_held_open_s': 120, 'denial_warn': 3, 'denial_crit': 10,
         'denial_window_min': 15, 'camera_offline_min': 15, 'motion_burst_count': 5, 'motion_burst_window_min': 30,
         'battery_warn': 20.0, 'battery_crit': 10.0, 'battery_cluster_gap_min': 60, 'anomaly_z': 4.0,
         'anomaly_sustain': 3, 'anomaly_min_baseline': 30, 'anomaly_min_dev_temp': 1.0,
         'anomaly_min_dev_bw_pct_points': 15.0}
OLD_FINGERPRINT = "f5b41232bfc836ae6d04b99b550e67d7"


class MovedConstantsUnchanged(unittest.TestCase):
    def test_thresholds_identical_and_shared(self):
        self.assertEqual(list(config.ALERT_THRESHOLDS.items()), list(OLD_T.items()))  # values and key order
        self.assertIs(alert_config.T, config.ALERT_THRESHOLDS)
        self.assertIs(mc.T, config.ALERT_THRESHOLDS)
        self.assertEqual((alert_config.HISTORY_DAYS, alert_config.MAX_EVIDENCE_EVENTS), (7, 10))

    def test_score_fingerprint_and_inputs_unchanged(self):
        self.assertEqual(mc.ScoringPolicy().fingerprint(), OLD_FINGERPRINT)
        self.assertEqual({k: mc.T[k] for k in mc._FORMULA_THRESHOLD_KEYS},
                         {k: OLD_T[k] for k in mc._FORMULA_THRESHOLD_KEYS})

    def test_event_semantics_identical(self):
        self.assertEqual(config.FAULT_RECOVERY_PAIRS, (("hvac_fault", "hvac_recovered"),
                         ("fire_alarm_triggered", "alarm_cleared"), ("link_down", "link_up"),
                         ("camera_offline", "camera_online")))
        self.assertEqual(config.FAULT_EVENTS, ("hvac_fault", "door_forced", "door_held_open", "link_down",
                                               "camera_offline", "fire_alarm_triggered"))
        self.assertEqual(config.NOT_COUNTED_EVENTS, ("heartbeat",))


if __name__ == "__main__":
    unittest.main()
