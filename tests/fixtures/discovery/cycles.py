"""Parent cycles (two-node, self-parent, cycle under a safety name): must not hang. Row format: single_building.py."""
CASE = [
    ("c1", "c2", "folder", "Loop A", None, "folder", "high", "auto", False),
    ("c2", "c1", "structure", "Loop B", None, "folder", "low", "review", False),
    ("c3", "c3", "structure", "Self", None, "folder", "low", "review", False),
    ("c4", "c5", "structure", "Fire Loop", None, "folder", "low", "review", True),
    ("c5", "c4", "structure", "Inner", None, "folder", "low", "review", True),
    ("c6", "c1", "analog-input", "Temp", None, "point", "high", "auto", False),
]
