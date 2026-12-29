"""Pick the team and the scheduled person for a ticket (DESIGN.md section 6, PLAN_STAGE3.md). Pure: the caller loads the rows."""
from __future__ import annotations

from collections.abc import Iterable, Mapping

PRIORITY = {"critical": "urgent", "warning": "normal", "info": "low"}
_RANK = {"info": 0, "warning": 1, "critical": 2}


def pick_team(rules: Iterable[Mapping], building_id: int | None, system_type: str | None,
              severity: str, working: bool = True) -> int | None:
    """The team of the most specific matching rule. None (use the default team) on no match or a tie.

    ``rules``: team_rules rows (team_id, building_id, system_type_code, min_severity, when); NULL = any.
    ``working``: inside the building's working hours. Of two equally narrow rules, one limited by time wins."""
    best, teams = (-1, False), set()
    for rule in rules:
        if (rule["building_id"] not in (None, building_id)
                or rule["system_type_code"] not in (None, system_type)
                or _RANK[severity] < _RANK[rule["min_severity"]]
                or rule.get("when", "always") not in ("always", "working" if working else "outside")):
            continue
        specificity = ((rule["building_id"] is not None) + (rule["system_type_code"] is not None),
                       rule.get("when", "always") != "always")
        if specificity > best:
            best, teams = specificity, set()
        if specificity == best:
            teams.add(rule["team_id"])
    return teams.pop() if len(teams) == 1 else None


def on_schedule(schedule: Iterable[Mapping], weekday: int, working: bool) -> int | None:
    """Who one team's schedule names for this weekday and time; None = the slot is empty."""
    slot = "working_user_id" if working else "outside_user_id"
    return next((row[slot] for row in schedule if row["weekday"] == weekday), None)
