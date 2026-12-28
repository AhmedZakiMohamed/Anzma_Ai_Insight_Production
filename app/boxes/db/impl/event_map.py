"""event_types.name -> (engine event type, unit): how the stored event names read in the engine and the evidence check.
hvac_fault / hvac_recovered / heartbeat are not used by any rule. Moved here from the old db_adapter (step 14) so that the
Analytics evidence check reads it through ``app.boxes.db.api``; ``app.boxes.db.api.EVENT_MAP`` is the same object."""

EVENT_MAP = {
    "door_forced": ("DOOR_FORCED", None), "door_held_open": ("DOOR_HELD_OPEN", "seconds"),
    "access_denied": ("ACCESS_DENIED", None), "access_granted": ("ACCESS_GRANTED", None),
    "link_down": ("LINK_DOWN", None), "link_up": ("LINK_UP", None),
    "camera_offline": ("CAMERA_OFFLINE", None), "camera_online": ("CAMERA_ONLINE", None),
    "fire_alarm_triggered": ("SMOKE_DETECTED", None), "alarm_cleared": ("ALARM_RESET", None),
}
