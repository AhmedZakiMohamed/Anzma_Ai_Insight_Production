"""What the first-time setup still needs (PLAN_STAGE6.md part 2). Worked out from the data each time; nothing is stored.
The step flags are for the whole installation; the gaps and team names follow the caller's scope."""
from __future__ import annotations

from app.boxes.db import api as da
from app.boxes.tickets.impl import mail
from app.boxes.tickets.impl.assignment import pick_team
from app.boxes.tickets.impl.teams import _in_scope, _keys, _require


def setup_status(cur, authz) -> dict:
    _require(authz, "teams.manage")
    teams = {t["team_id"]: t for t in da.team_rows(cur)}
    ids = list(teams)
    default = next((i for i, t in teams.items() if t["is_default"]), None)
    rules = da.team_rule_rows(cur, ids) if ids else []
    members: dict[int, set[int]] = {i: set() for i in ids}
    for row in da.team_member_rows(cur, ids) if ids else []:
        members[row["team_id"]].add(row["user_id"])
    everyone = {u for i, t in teams.items() for u in (*members[i], t["leader_user_id"]) if u is not None}
    active = {p["user_id"] for p in (da.team_people(cur, sorted(everyone)) if everyone else []) if p["active"]}
    seen: dict[tuple, bool] = {}

    def opens(user_id: int, pair: dict) -> bool:
        key = (user_id, pair["building_id"], pair["system_type_code"])
        if key not in seen:
            seen[key] = mail._can_work(cur, user_id, pair)
        return seen[key]

    def visible(team: dict) -> bool:   # as on the Teams screen: a limited account does not learn hidden team names
        return _in_scope(authz, team["is_default"], _keys([r for r in rules if r["team_id"] == team["team_id"]]))

    gaps = []
    for pair in da.equipment_systems(cur):
        if not authz.allows_scope(pair["building_id"], pair["system_type_code"]):
            continue
        for severity, working in ((s, w) for s in ("critical", "warning", "info") for w in (True, False)):
            team_id = pick_team(rules, pair["building_id"], pair["system_type_code"], severity, working) or default
            team = teams.get(team_id)
            if team and any(opens(u, pair) for u in (*members[team_id], team["leader_user_id"]) if u in active):
                continue
            gaps.append({"building_code": pair["building_code"], "system_type_code": pair["system_type_code"],
                         "team_name": team["name"] if team and visible(team) else None})
            break
    counts = da.setup_counts(cur)
    ready = default is not None and teams[default]["leader_user_id"] is not None and bool(members[default])
    return {"has_team": bool(teams),
            "steps": {"roles": counts["roles"] > 0, "people": counts["people"] > 0, "teams": ready,
                      "coverage": bool(teams) and not gaps},
            "gaps": gaps}
