"""One building, typed containers (generic BMS). Row: (external_id, parent, vendor_type, name, path, kind, band, state, safety).
band: high >= 0.85, low 0 < c < 0.85, zero = 0. Expectations from docs/plans/specs/discovery/classification-rules.md."""
ASSETS = [{"asset_id": 1, "asset_code": "AHU-01", "name": "Air Handler 1"}, {"asset_id": 2, "asset_code": "AHU-2", "name": "Air Handling Unit 2"},
          {"asset_id": 3, "asset_code": "CH-1", "name": "Chiller 1"}]
CASE = [
    ("srv", None, "server", "BMS Server 1", None, "source", "high", "auto", False),
    ("b1", "srv", "building", "HQ Tower", "/BMS Server 1", "building", "high", "auto", False),
    ("f1", "b1", "floor", "Level 1", "/BMS Server 1/HQ Tower", "floor", "high", "auto", False),
    ("f2", "b1", "floor", "L2", "/BMS Server 1/HQ Tower", "floor", "high", "auto", False),
    ("z1", "f1", "room", "Lobby", None, "zone", "high", "auto", False),
    ("z2", "f1", "device", "Office 101", None, "zone", "low", "review", False),
    ("z2t", "z2", "analog-input", "Room Temp", None, "point", "high", "auto", False),
    ("ahu1", "f2", "AHU", "AHU-01", None, "equipment", "high", "auto", False),             # exact asset code: 1.0, unique
    ("ahu2", "f2", "AHU", "AHU-02", None, "equipment", "high", "review", False),           # best asset AHU-2 is fuzzy (< 1.0)
    ("ch1", "f2", "device", "Chiller 3", None, "equipment", "high", "auto", False),        # L7 fixed: Chiller 1 has other digits, no candidate
    ("p1", "ahu1", "analog-input", "Supply Air Temp", None, "point", "high", "auto", False),
    ("p2", "ahu1", "analog-input", "Outdoor Air Temp", None, "point", "high", "auto", False),    # L4 fixed: whole token outdoor is not a door
    ("p3", "ahu1", "binary-input", "Fan Status", None, "point", "high", "auto", False),
    ("m1", "f1", "meter", "Main Meter", None, "equipment", "high", "auto", False),
    ("p4", "m1", "analog-input", "Active Power kW", None, "point", "high", "auto", False),
]
