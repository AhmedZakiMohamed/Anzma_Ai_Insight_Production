"""BACnet/IP instance settings (from runtime ``settings``; BACnet itself has no credentials)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from .transport import parse_address

MAX_DEVICES = 64


@dataclass(frozen=True)
class BacnetConfig:
    devices: tuple[tuple[str, int], ...]
    timeout: float = 3.0
    retries: int = 1
    max_objects: int = 2000

    def __post_init__(self) -> None:
        if not 1 <= len(self.devices) <= MAX_DEVICES or len(set(self.devices)) != len(self.devices):
            raise ValueError(f"1 to {MAX_DEVICES} distinct device addresses are required")
        if not 0.05 <= self.timeout <= 60 or not 0 <= self.retries <= 5 or not 1 <= self.max_objects <= 20000:
            raise ValueError("timeout, retries or max_objects out of range")

    @classmethod
    def from_settings(cls, settings: Mapping[str, Any]) -> "BacnetConfig":
        raw = settings.get("device_addresses")
        if not isinstance(raw, str) or not raw.strip():
            raise ValueError("device_addresses must be a comma-separated list of host[:port]")
        devices = tuple(parse_address(part) for part in raw.split(",") if part.strip())
        try:
            return cls(devices, float(settings.get("timeout_seconds", 3.0)), int(settings.get("retries", 1)),
                       int(settings.get("max_objects", 2000)))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"invalid BACnet settings: {type(exc).__name__}") from None
