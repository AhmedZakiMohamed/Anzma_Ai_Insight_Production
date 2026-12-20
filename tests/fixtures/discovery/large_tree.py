"""About 2,000 nodes built by a function: server > building > 20 floors > (4 equipment x 23 points, 1 fire folder x 2 detectors).
Row format: single_building.py."""


def build():
    rows = [("srv", None, "server", "Plant BMS", None, "source", "high", "auto", False),
            ("b", "srv", "building", "Plant HQ", None, "building", "high", "auto", False)]
    for f in range(20):
        floor = f"f{f:02d}"
        rows.append((floor, "b", "floor", f"Level {f}", None, "floor", "high", "auto", False))
        for e, vtype in enumerate(("AHU", "FCU", "VAV", "meter")):
            eq = f"{floor}-e{e}"
            rows.append((eq, floor, vtype, f"{vtype.upper()} {f}-{e}", None, "equipment", "high", "auto", False))
            rows += [(f"{eq}-p{p:02d}", eq, "analog-input", f"Point {p}", None, "point", "high", "auto", False) for p in range(23)]
        fire = f"{floor}-fire"
        rows.append((fire, floor, "folder", "Fire Alarm", None, "folder", "high", "review", True))
        rows += [(f"{fire}-d{d}", fire, "binary-input", f"Detector {d}", None, "point", "high", "review", True) for d in range(2)]
    return rows
