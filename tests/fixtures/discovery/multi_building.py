"""Campus BMS listing several buildings under one source (one source = one building: building nodes need review). Row format: single_building.py."""
MULTI = True
CASE = [
    ("srv", None, "server", "Campus BMS", None, "source", "high", "auto", False),
    ("b1", "srv", "building", "Building A", None, "building", "high", "review", False),
    ("b2", "srv", "site", "North Site", None, "building", "high", "review", False),
    ("t2", "srv", "structure", "Tower 2", None, "building", "high", "review", False),       # building.name also counts
    ("b3", "srv", "folder", "Building C", None, "building", "high", "review", False),     # L5 fixed: a folder-typed container takes its name's kind
    ("b1f1", "b1", "floor", "Ground Floor", None, "floor", "high", "auto", False),
    ("b2f1", "b2", "floor", "Level 1", None, "floor", "high", "auto", False),
    ("t2f1", "t2", "structure", "Basement", None, "floor", "high", "auto", False),
    ("b3f1", "b3", "folder", "Level 1", None, "floor", "high", "auto", False),           # L5 fixed
    ("b3a", "b3f1", "AHU", "AHU 1", None, "equipment", "high", "auto", False),
]
