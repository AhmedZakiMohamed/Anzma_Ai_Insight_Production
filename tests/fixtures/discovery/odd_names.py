"""Other-language, glued, abbreviated and blank names. Row format: single_building.py."""
CASE = [
    ("r", None, "server", "خادم المبنى", None, "source", "high", "auto", False),
    ("a1", "r", "structure", "الطابق الأول", None, "folder", "low", "review", False),   # L1
    ("a2", "a1", "structure", "غرفة 101", None, "unknown", "zero", "review", False),                                  # L1
    ("a3", "r", "structure", "Floor 2 الطابق الثاني", None, "floor", "high", "auto", False),
    ("a4", "a3", "structure", "Kältemaschine 1", None, "unknown", "zero", "review", False),       # L1 (German: chiller)
    ("a5", "a3", "structure", "Room1Temp", None, "unknown", "zero", "review", False),                 # L2
    ("a6", "a3", "structure", "AHU01", None, "equipment", "high", "auto", False),
    ("a7", "a3", "structure", "Phase L1 kW", None, "point", "low", "review", False),                  # L6 fixed: L1 is a floor only when nothing else matches
    ("a8", "a3", "structure", "Lobby AHU", None, "equipment", "high", "auto", False),                # L6 fixed: equipment words beat zone words
    ("a9", "a3", "structure", "TRANE_RTU_3", None, "unknown", "zero", "review", False),               # L3
    ("a10", "a3", "structure", "   ", None, "unknown", "zero", "review", False),
    ("a11", "a3", "structure", "ÉTAGE 5", None, "unknown", "zero", "review", False),             # L1 (French: floor)
    ("a12", "a3", "structure", "supply_air_TEMP", None, "point", "low", "review", False),
    ("a13", "a3", "structure", "L2", None, "floor", "low", "review", False),                         # floor.token: bare L2 alone
]
