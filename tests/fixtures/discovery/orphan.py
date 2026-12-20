"""Nodes whose parent is not listed. An orphan cannot inherit safety from a missing parent; only its own path can flag it. Row format:
single_building.py."""
CASE = [
    ("o1", "missing-1", "AHU", "AHU-9", None, "equipment", "high", "auto", False),
    ("o2", "o1", "analog-input", "Zone Temp", None, "point", "high", "auto", False),
    ("o3", "gone", "structure", "Panel X", None, "equipment", "high", "auto", False),
    ("o4", "gone-2", "structure", "Status", None, "point", "low", "review", False),
    ("o5", "gone-3", "structure", "Status", "/Site/Fire Alarm/Panel 2", "point", "low", "review", True),
]
