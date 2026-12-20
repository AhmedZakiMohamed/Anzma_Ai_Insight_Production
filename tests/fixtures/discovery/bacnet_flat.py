"""BACnet/IP raw tree as the connector lists it: flat devices, type 'bacnet_device', no parent, no path, name = object-name (may be
missing). No type rule matches, so the kind comes from the name only. Row format: single_building.py."""
CASE = [
    ("bacnet:device:1001", None, "bacnet_device", "AHU-1 Controller", None, "equipment", "high", "auto", False),
    ("bacnet:device:1002", None, "bacnet_device", "VAV-3-12", None, "equipment", "high", "auto", False),
    ("bacnet:device:1003", None, "bacnet_device", "Zone Temp Sensor 4", None, "point", "low", "review", False),   # L6 fixed: a leaf with a value word is a point
    ("bacnet:device:1004", None, "bacnet_device", "JACE-01", None, "unknown", "zero", "review", False),          # L3: vendor name
    ("bacnet:device:1005", None, "bacnet_device", None, None, "unknown", "zero", "review", False),
    ("bacnet:device:1006", None, "bacnet_device", "Fire Panel Gateway", None, "equipment", "high", "review", True),
]
