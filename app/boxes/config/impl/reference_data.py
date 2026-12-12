"""Reference data: canonical system-type codes, equipment-health event semantics, alert thresholds."""

SYSTEM_CODES = [
    "HVAC",
    "NETWORKING",
    "ACCESS_CONTROL",
    "CCTV",
    "FIRE_ALARM",
]

# Event semantics for equipment-health analytics (moved from app/domain/analytics/equipment_health.py, G-68).
FAULT_RECOVERY_PAIRS = (("hvac_fault", "hvac_recovered"), ("fire_alarm_triggered", "alarm_cleared"),
                        ("link_down", "link_up"), ("camera_offline", "camera_online"))
FAULT_EVENTS = ("hvac_fault", "door_forced", "door_held_open", "link_down", "camera_offline",
                "fire_alarm_triggered")
NOT_COUNTED_EVENTS = ("heartbeat",)

# Alert thresholds (moved verbatim from app/domain/alerts/alert_config.py, G-69; alert_config.T is this same dict).
ALERT_THRESHOLDS = dict(
    hvac_temp_warn=29.0, hvac_temp_crit=32.0,
    server_temp_warn=25.0, server_temp_crit=30.0,
    reading_gap_min=20,   # telemetry cadence in the demo seed is 15 min (was 10 for 5-min data)
    # bandwidth_util is a percentage. These are provisional utilization thresholds until
    # per-link capacity/configuration is available.
    bandwidth_warn_pct=80.0, bandwidth_crit_mean_pct=90.0, bandwidth_sustain=3,
    packet_loss_warn=1.0, packet_loss_crit_mean=3.0, packet_loss_sustain=3,
    link_flap_count=3, link_flap_window_min=30,
    door_held_open_s=120,
    denial_warn=3, denial_crit=10, denial_window_min=15,   # warn=3: seed scenario of 3 denied badges in 10 min
    camera_offline_min=15,
    motion_burst_count=5, motion_burst_window_min=30,
    battery_warn=20.0, battery_crit=10.0, battery_cluster_gap_min=60,
    anomaly_z=4.0, anomaly_sustain=3, anomaly_min_baseline=30,
    anomaly_min_dev_temp=1.0, anomaly_min_dev_bw_pct_points=15.0,
)
