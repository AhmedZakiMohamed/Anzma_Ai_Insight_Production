"""Types of the Tickets box (re-exported by ``api.py``)."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field


@dataclass(frozen=True)
class TeamInput:
    """The team form (DESIGN.md section 5). ``team_id`` None = a new team. ``rules`` = what the team gets:
    {"building_code": str | None, "system_type_code": str | None, "min_severity": "info" | "warning" | "critical"}."""
    name: str
    role_id: int
    urgent_hours: int
    normal_hours: int
    low_hours: int
    helps_with: str = ""
    members: Sequence[int] = ()
    leader_user_id: int | None = None
    manager_user_id: int | None = None
    on_duty_user_id: int | None = None
    rules: Sequence[dict] = field(default_factory=tuple)
    is_default: bool = False
    notes: str = ""
    team_id: int | None = None


class TeamError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message
