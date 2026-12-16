"""Canonical metric units and the CLOSED unit-conversion table.

Nothing outside this table can be named in a mapping. ``METRIC_UNITS`` must equal Core's seeded ``metric_types``
(tests/integration/test_ebo_core_compat.py asserts it). Moved unchanged from the EBO connector.
"""
from __future__ import annotations

import math
from typing import Any, Callable, Mapping

METRIC_UNITS: Mapping[str, str] = {
    "temperature": "C", "humidity": "%", "power_kw": "kW", "cpu_load": "%", "packet_loss": "%",
    "bandwidth_util": "%", "smoke_level": "%/m", "camera_fps": "fps"}

# name -> (source unit, target unit, function)
CONVERSIONS: Mapping[str, tuple[str, str, Callable[[float], float]]] = {
    "identity_C": ("C", "C", lambda v: v),
    "identity_percent": ("%", "%", lambda v: v),
    "identity_kW": ("kW", "kW", lambda v: v),
    "identity_percent_per_m": ("%/m", "%/m", lambda v: v),
    "identity_fps": ("fps", "fps", lambda v: v),
    "degF_to_C": ("degF", "C", lambda v: (v - 32.0) * 5.0 / 9.0),
    "K_to_C": ("K", "C", lambda v: v - 273.15),
    "W_to_kW": ("W", "kW", lambda v: v / 1000.0),
}


def finite(value: Any) -> bool:
    """A real finite number (a bool is not a number). An int too large to convert to a float is not finite either: ``math.isfinite`` raises
    OverflowError for it, which must never escape into a run (one such value would stop the whole instance)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False
