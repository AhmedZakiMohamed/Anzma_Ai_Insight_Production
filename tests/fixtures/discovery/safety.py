"""Safety names: words, CamelCase, digits, abbreviations, and a nested safety branch with empty paths. Row format: single_building.py."""
CASE = [
    ("s1", None, "folder", "Fire Alarm", None, "folder", "high", "review", True),
    ("s2", "s1", "structure", "Panel A", None, "equipment", "high", "review", True),          # inherited, path missing
    ("s3", "s2", "structure", "Loop 1", "", "folder", "low", "review", True),                 # inherited, path empty
    ("s4", "s3", "analog-input", "Detector 12", "", "point", "high", "review", True),         # inherited from 3 levels up
    ("s5", None, "folder", "HVAC", None, "folder", "high", "auto", False),
    ("s6", "s5", "device", "FireAlarmPanel2", None, "unknown", "zero", "review", True),       # L2: no kind, safety caught
    ("s7", "s5", "device", "EMERGENCYPOWER", None, "unknown", "zero", "review", True),
    ("s8", "s5", "device", "Door01", None, "unknown", "zero", "review", True),
    ("s9", "s5", "AHU", "SmokeDamper_3", None, "equipment", "high", "review", True),
    ("s10", "s5", "device", "Gen 1 Emerg.", None, "unknown", "zero", "review", True),         # L3 fixed: substring emerg
    ("s11", "s5", "binary-input", "EPO Status", None, "point", "high", "review", True),        # L3 fixed: whole word epo (emergency power off)
    ("s12", "s5", "binary-input", "FSD-3 End Switch", None, "point", "high", "review", True),  # L3 fixed: substring fsd (fire/smoke damper)
    ("s13", "s5", "binary-input", "Outdoor Air Damper", None, "point", "high", "auto", False),   # L4 fixed: whole token outdoor is not a door
    ("s14", "s5", "analog-input", "Smoke3", None, "point", "high", "review", True),
    ("s15", "s5", "binary-input", "Sprinkler_Valve_Tamper", None, "point", "high", "review", True),
    ("s16", "s5", "AHU", "AHU 1", "/Site/Life-Safety", "equipment", "high", "review", True),  # from the path
    ("s17", "s5", "binary-input", "Access_Ctrl_Door_Contact", None, "point", "high", "review", True),
    ("s18", "s5", "binary-input", "FACP Trouble", None, "point", "high", "review", True),     # fire alarm control panel abbreviation
    ("s19", "s5", "binary-input", "ATS Position", None, "point", "high", "review", True),     # whole word ats (transfer switch)
    ("s20", "s5", "binary-input", "Stats Summary", None, "point", "high", "auto", False),     # 'ats' inside a word is not flagged
    ("s21", "s5", "binary-input", "Door 3", None, "point", "high", "review", True),
    ("s22", "s5", "binary-input", "Outdoor Door", None, "point", "high", "review", True),     # a real door named with outdoor
]
