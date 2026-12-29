"""Pick the team for an incident ticket (DESIGN.md section 6). Pure: the caller loads the rules."""
from __future__ import annotations

from collections.abc import Iterable, Mapping

PRIORITY = {"critical": "urgent", "warning": "normal", "info": "low"}
_RANK = {"info": 0, "warning": 1, "critical": 2}


def pick_team(rules: Iterable[Mapping], building_id: int | None, system_type: str | None,
              severity: str) -> int | None:
    """The team of the most specific matching rule. None (use the default team) on no match or a tie.

    ``rules``: team_rules rows (team_id, building_id, system_type_code, min_severity); NULL = any."""
    best, teams = -1, set()
    for rule in rules:
        if (rule["building_id"] not in (None, building_id)
                or rule["system_type_code"] not in (None, system_type)
                or _RANK[severity] < _RANK[rule["min_severity"]]):
            continue
        specificity = (rule["building_id"] is not None) + (rule["system_type_code"] is not None)
        if specificity > best:
            best, teams = specificity, set()
        if specificity == best:
            teams.add(rule["team_id"])
    return teams.pop() if len(teams) == 1 else None
