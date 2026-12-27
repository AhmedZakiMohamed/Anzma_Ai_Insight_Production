"""The canonical metric catalogue (version 2) and the CLOSED unit-conversion table.

This module is the connector-side definition of every Core metric. Core's ``metric_types`` table (migration 031 on top of the base
seed) is the runtime authority that Core validates against; ``tests/unit/test_metric_catalogue.py`` (migration text) and
``tests/integration/test_metric_catalogue_migration.py`` (a real PostgreSQL) fail if the two ever differ, so adding a metric
means: one entry in ``METRICS`` here, one migration row, one parity-checked test update. Nothing else in Core, the engine, an
adapter or the analytics changes.

What a metric definition states (and why):
  * ``unit``         the ONE canonical unit. Core stores and accepts only this unit; connectors convert, Core never does.
  * ``dimension``    the physical dimension of that unit. Every unit and every conversion declares its dimension, so a mapping
                     can never turn a power into an energy, a flow rate into a volume, or a temperature into a pressure.
  * ``kind``         INSTANTANEOUS (a reading at a moment, e.g. kW, m3/h) or CUMULATIVE (a counter that only grows, e.g. kWh).
  * ``aggregation``  how a period is summarised: MEAN for instantaneous values, DELTA (last minus first, counter-reset aware)
                     for cumulative ones. A cumulative value must never be averaged or summed.
  * ``min/max_plausible``  physical sanity bounds. Core stores an out-of-range value with quality BAD (it is never silently
                     dropped or "fixed"). None = no bound declared (every pre-version-2 metric keeps its NULL bounds).
  * ``systems``      the Core system types a metric may be reported for (``metric_type_system_compat``).

Nothing outside ``METRICS`` and ``CONVERSIONS`` can be named in a Site Mapping. There is no free-text metric.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Callable, Mapping

CATALOGUE_VERSION = 2          # 1 = the original eight metrics; 2 = + energy_kwh, chilled_water_flow, differential_pressure, valve_position, co2_concentration

INSTANTANEOUS, CUMULATIVE = "INSTANTANEOUS", "CUMULATIVE"
MEAN, DELTA = "MEAN", "DELTA"
KINDS = (INSTANTANEOUS, CUMULATIVE)
AGGREGATIONS = {INSTANTANEOUS: MEAN, CUMULATIVE: DELTA}   # one aggregation per kind; enforced here and by a CHECK constraint in Core


@dataclass(frozen=True)
class MetricDef:
    code: str
    description: str
    dimension: str
    unit: str
    kind: str = INSTANTANEOUS
    min_plausible: float | None = None
    max_plausible: float | None = None
    systems: tuple[str, ...] = ()
    since: int = 1

    @property
    def aggregation(self) -> str:
        return AGGREGATIONS[self.kind]

    @property
    def cumulative(self) -> bool:
        return self.kind == CUMULATIVE


METRICS: tuple[MetricDef, ...] = (
    # ---- version 1: the original eight (values, ids and NULL plausible bounds are unchanged) ----
    MetricDef("temperature", "Temperature of air, water or equipment.", "temperature", "C", systems=("HVAC",)),
    MetricDef("humidity", "Relative humidity.", "ratio", "%", systems=("HVAC",)),
    MetricDef("power_kw", "Instantaneous active electrical power (a rate, kW). Not energy: see energy_kwh.", "power", "kW", systems=("HVAC",)),
    MetricDef("cpu_load", "Processor load of a network device.", "ratio", "%", systems=("NETWORKING",)),
    MetricDef("packet_loss", "Packet loss of a network link.", "ratio", "%", systems=("NETWORKING",)),
    MetricDef("bandwidth_util", "Bandwidth utilisation of a network link, as a percentage of its capacity.", "ratio", "%", systems=("NETWORKING",)),
    MetricDef("smoke_level", "Smoke obscuration of a smoke detector.", "obscuration", "%/m", systems=("FIRE_ALARM",)),
    MetricDef("camera_fps", "Frame rate delivered by a camera.", "frequency", "fps", systems=("CCTV",)),
    # ---- version 2: HVAC and energy ----
    MetricDef("energy_kwh", "Accumulated active energy from a meter register (a counter that only grows, kWh). Not power: see power_kw.",
              "energy", "kWh", kind=CUMULATIVE, min_plausible=0.0, systems=("HVAC",), since=2),
    MetricDef("chilled_water_flow", "Instantaneous chilled-water volumetric flow rate (m3/h). Not an accumulated volume.",
              "volumetric_flow", "m3/h", min_plausible=-1.0, max_plausible=100000.0, systems=("HVAC",), since=2),
    MetricDef("differential_pressure", "Pressure DIFFERENCE between two points of a water or air system (kPa). Not an absolute or gauge pressure.",
              "pressure", "kPa", min_plausible=-1000.0, max_plausible=5000.0, systems=("HVAC",), since=2),
    MetricDef("valve_position", "Valve opening position, 0 % closed to 100 % open (feedback or command value as the point reports it).",
              "ratio", "%", min_plausible=-5.0, max_plausible=105.0, systems=("HVAC",), since=2),
    MetricDef("co2_concentration", "Carbon dioxide concentration of air, volume fraction in parts per million.",
              "volume_fraction", "ppm", min_plausible=0.0, max_plausible=10000.0, systems=("HVAC",), since=2),
)

METRIC_CATALOGUE: Mapping[str, MetricDef] = {m.code: m for m in METRICS}
METRIC_UNITS: Mapping[str, str] = {m.code: m.unit for m in METRICS}   # kept for every existing importer: code -> canonical unit

# unit -> physical dimension. A conversion may only join two units of ONE dimension; a metric's unit must have its dimension.
UNIT_DIMENSIONS: Mapping[str, str] = {
    "C": "temperature", "degF": "temperature", "K": "temperature",
    "%": "ratio", "%/m": "obscuration", "fps": "frequency",
    "kW": "power", "W": "power",
    "kWh": "energy", "Wh": "energy", "MWh": "energy",
    "m3/h": "volumetric_flow", "L/s": "volumetric_flow", "L/min": "volumetric_flow", "L/h": "volumetric_flow", "gpm_us": "volumetric_flow",
    "kPa": "pressure", "Pa": "pressure", "bar": "pressure", "psi": "pressure",
    "ppm": "volume_fraction",
}

_GPM_US_TO_M3H = 0.003785411784 * 60.0    # 1 US gallon = 3.785411784 L (exact definition)
_PSI_TO_KPA = 6.894757293168              # 1 psi = 6894.757293168 Pa (exact to the precision shown)

# name -> (source unit, target unit, function). Each is exact and deterministic; a conversion that needs a second quantity
# (temperature, density, molar mass ...) is deliberately NOT here: mg/m3 -> ppm, mass flow -> volume flow, and so on.
CONVERSIONS: Mapping[str, tuple[str, str, Callable[[float], float]]] = {
    "identity_C": ("C", "C", lambda v: v),
    "identity_percent": ("%", "%", lambda v: v),
    "identity_kW": ("kW", "kW", lambda v: v),
    "identity_percent_per_m": ("%/m", "%/m", lambda v: v),
    "identity_fps": ("fps", "fps", lambda v: v),
    "degF_to_C": ("degF", "C", lambda v: (v - 32.0) * 5.0 / 9.0),
    "K_to_C": ("K", "C", lambda v: v - 273.15),
    "W_to_kW": ("W", "kW", lambda v: v / 1000.0),
    # energy (cumulative)
    "identity_kWh": ("kWh", "kWh", lambda v: v),
    "Wh_to_kWh": ("Wh", "kWh", lambda v: v / 1000.0),
    "MWh_to_kWh": ("MWh", "kWh", lambda v: v * 1000.0),
    # volumetric flow rate
    "identity_m3h": ("m3/h", "m3/h", lambda v: v),
    "Ls_to_m3h": ("L/s", "m3/h", lambda v: v * 3.6),
    "Lmin_to_m3h": ("L/min", "m3/h", lambda v: v * 0.06),
    "Lh_to_m3h": ("L/h", "m3/h", lambda v: v / 1000.0),
    "gpm_us_to_m3h": ("gpm_us", "m3/h", lambda v: v * _GPM_US_TO_M3H),
    # pressure difference
    "identity_kPa": ("kPa", "kPa", lambda v: v),
    "Pa_to_kPa": ("Pa", "kPa", lambda v: v / 1000.0),
    "bar_to_kPa": ("bar", "kPa", lambda v: v * 100.0),
    "psi_to_kPa": ("psi", "kPa", lambda v: v * _PSI_TO_KPA),
    # concentration
    "identity_ppm": ("ppm", "ppm", lambda v: v),
}


def unit_dimension(unit: str) -> str | None:
    return UNIT_DIMENSIONS.get(unit)


def conversions_for(metric_code: str) -> tuple[str, ...]:
    """Names of the conversions whose target is the metric's canonical unit (the only ones a mapping may use for it)."""
    unit = METRIC_UNITS[metric_code]
    return tuple(name for name, (_src, target, _fn) in CONVERSIONS.items() if target == unit)


def accepted_source_units(metric_code: str) -> tuple[str, ...]:
    """Source units a mapping can declare for this metric (each reaches the canonical unit by exactly one declared conversion)."""
    return tuple(CONVERSIONS[name][0] for name in conversions_for(metric_code))


def validate_catalogue() -> None:
    """Internal consistency of the catalogue. Runs at import (a broken catalogue must never load) and in the unit tests."""
    seen: set[str] = set()
    for m in METRICS:
        if m.code in seen:
            raise RuntimeError(f"catalogue: duplicate metric {m.code}")
        seen.add(m.code)
        if m.kind not in KINDS:
            raise RuntimeError(f"catalogue: {m.code} has an unknown kind")
        if UNIT_DIMENSIONS.get(m.unit) != m.dimension:
            raise RuntimeError(f"catalogue: the unit of {m.code} does not belong to its dimension")
        if m.min_plausible is not None and m.max_plausible is not None and m.min_plausible > m.max_plausible:
            raise RuntimeError(f"catalogue: {m.code} has an inverted plausible range")
        if m.cumulative and (m.min_plausible is None or m.min_plausible < 0):
            raise RuntimeError(f"catalogue: cumulative metric {m.code} must declare a non-negative lower bound")
        if not m.systems or not m.description:
            raise RuntimeError(f"catalogue: {m.code} needs systems and a description")
        if not any(CONVERSIONS[n][0] == m.unit for n in conversions_for(m.code)):
            raise RuntimeError(f"catalogue: {m.code} has no identity conversion for its own unit")
    for name, (src, target, fn) in CONVERSIONS.items():
        if UNIT_DIMENSIONS.get(src) is None or UNIT_DIMENSIONS.get(src) != UNIT_DIMENSIONS.get(target):
            raise RuntimeError(f"catalogue: conversion {name} joins units of different dimensions")
        if not math.isfinite(fn(1.0)):
            raise RuntimeError(f"catalogue: conversion {name} is not finite")


validate_catalogue()


def finite(value: Any) -> bool:
    """A real finite number (a bool is not a number). An int too large to convert to a float is not finite either: ``math.isfinite`` raises
    OverflowError for it, which must never escape into a run (one such value would stop the whole instance)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False
