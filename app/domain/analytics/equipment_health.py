"""Shared event semantics for deterministic equipment-health analytics."""

FAULT_RECOVERY_PAIRS = (("hvac_fault", "hvac_recovered"), ("fire_alarm_triggered", "alarm_cleared"),
                        ("link_down", "link_up"), ("camera_offline", "camera_online"))
FAULT_EVENTS = ("hvac_fault", "door_forced", "door_held_open", "link_down", "camera_offline",
                "fire_alarm_triggered")
NOT_COUNTED_EVENTS = ("heartbeat",)
