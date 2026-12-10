"""Shell-owned health types (docs/BLACK_BOX_ARCHITECTURE.md section 7). Boxes return plain data; they never import this."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

STATUSES = ("ok", "degraded", "down")


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    latency_ms: float | None
    message: str


@dataclass(frozen=True)
class BoxHealth:
    box: str
    status: str                       # "ok" | "degraded" | "down"
    contract_version: str
    checks: tuple[Check, ...]

    @classmethod
    def from_box(cls, raw: Mapping[str, Any]) -> "BoxHealth":
        """Plain data from a box's ``health()`` -> BoxHealth. An unknown status counts as "down" (fail closed)."""
        status = raw["status"] if raw.get("status") in STATUSES else "down"
        checks = tuple(Check(str(c["name"]), bool(c["ok"]), c.get("latency_ms"), str(c.get("message", "")))
                       for c in raw.get("checks", ()))
        return cls(str(raw["box"]), status, str(raw.get("contract_version", "")), checks)

    @classmethod
    def failed(cls, box: str, reason: str) -> "BoxHealth":
        return cls(box, "down", "", (Check("health", False, None, reason),))
