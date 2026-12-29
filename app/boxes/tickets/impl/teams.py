"""Team rules. A team's authority is one existing role: joining grants it, through the Identity box's escalation guard.
Leaving removes it only when the caller says so, only if a team gave it, and never while another team of the user carries it."""
from __future__ import annotations

from dataclasses import asdict

from app.boxes.db import api as da
from app.boxes.identity import api as identity
from app.boxes.tickets.types import TeamError, TeamInput

SEVERITIES = ("info", "warning", "critical")
WHEN = ("always", "working", "outside")
SLOTS = ("working_user_id", "outside_user_id")
MAX_HOURS = 8760
MAX_MEMBERS, MAX_RULES, MAX_PEOPLE = 200, 100, 10
_NOT_FOUND = (404, "TEAM_NOT_FOUND", "The team does not exist.")


def _require(authz, *permissions: str) -> None:
    if not any(authz.allows(p) for p in permissions):
        raise TeamError(403, "AUTH_FORBIDDEN", "This account does not have permission for this action.")


def _invalid(message: str, code: str = "TEAM_INVALID") -> TeamError:
    return TeamError(422, code, message)


def _in_scope(authz, is_default: bool, rules: list[tuple]) -> bool:
    """A restricted account manages a team only while everything it gets is inside its scope. The default team catches
    anything, and a team without rules belongs to nobody in particular, so both need an unrestricted account."""
    if authz.is_unrestricted:
        return True
    return not is_default and bool(rules) and all(authz.allows_scope(b, s) for b, s, *_ in rules)


def _rules_of(cur, team_ids: list[int]) -> dict[int, list[dict]]:
    found: dict[int, list[dict]] = {i: [] for i in team_ids}
    for row in da.team_rule_rows(cur, team_ids):
        found[row["team_id"]].append(row)
    return found


def _members_of(cur, team_ids: list[int]) -> dict[int, dict[int, bool]]:
    """team_id -> {user_id: whether the team gave them its role}."""
    found: dict[int, dict[int, bool]] = {i: {} for i in team_ids}
    for row in da.team_member_rows(cur, team_ids):
        found[row["team_id"]][row["user_id"]] = row["role_granted"]
    return found


def _keys(rules: list[dict]) -> list[tuple]:
    return [(r["building_id"], r["system_type_code"], r["min_severity"], r.get("when", "always")) for r in rules]


def _load(cur, team_id: int, authz) -> tuple[dict, dict[int, bool], list[dict]]:
    rows = da.team_rows(cur, team_id)
    if rows:
        rules = _rules_of(cur, [team_id])[team_id]
        if _in_scope(authz, rows[0]["is_default"], _keys(rules)):
            return rows[0], _members_of(cur, [team_id])[team_id], rules
    raise TeamError(*_NOT_FOUND)


def _resolve_rules(cur, rules) -> list[tuple]:
    if len(rules) > MAX_RULES:
        raise _invalid(f"A team takes at most {MAX_RULES} rules.")
    wanted = [(r.get("building_code"), r.get("system_type_code"), r.get("min_severity"), r.get("when", "always"))
              for r in rules]
    _no_nul(*(text for row in wanted for text in row))
    buildings = da.building_ids_by_code(cur, [b for b, *_ in wanted if b is not None])
    systems = da.known_system_codes(cur, [s for _, s, *_ in wanted if s is not None])
    out = []
    for building, system, severity, when in wanted:
        if building is not None and building not in buildings:
            raise _invalid("The selected building does not exist.")
        if system is not None and system not in systems:
            raise _invalid("The selected system type does not exist.")
        if severity not in SEVERITIES:
            raise _invalid("The lowest severity is info, warning or critical.")
        if when not in WHEN:
            raise _invalid("A rule applies always, in working hours or outside working hours.")
        out.append((buildings.get(building), system, severity, when))
    if len({(b, s) for b, s, *_ in out}) != len(out):
        raise _invalid("Each building and system pair can appear once.")
    return out


def _no_nul(*texts: str | None) -> None:
    """PostgreSQL text cannot hold NUL; the driver would fail with a 500."""
    if any("\x00" in t for t in texts if t):
        raise _invalid("Text cannot contain the NUL character.")


def _check_fields(team: TeamInput) -> None:
    _no_nul(team.name, team.helps_with, team.notes)
    if not 1 <= len(team.name.strip()) <= 100:
        raise _invalid("A team name has 1 to 100 characters.")
    if len(team.helps_with) > 500 or len(team.notes) > 2000:
        raise _invalid("Helps with takes 500 characters and notes 2000.")
    if not all(1 <= h <= MAX_HOURS for h in (team.urgent_hours, team.normal_hours, team.low_hours)):
        raise _invalid(f"Time allowed is 1 to {MAX_HOURS} hours.")
    if len(team.members) > MAX_MEMBERS or len(set(team.members)) != len(team.members):
        raise _invalid(f"List each member once, at most {MAX_MEMBERS}.")
    if team.on_duty_user_id is not None and team.on_duty_user_id not in team.members:
        raise _invalid("The person on duty must be a member of the team.")
    if not 0 <= team.escalate_after_hours <= MAX_HOURS:
        raise _invalid(f"The escalation delay is 0 to {MAX_HOURS} hours.")
    days = [s.get("weekday") for s in team.schedule]
    if len(set(days)) != len(days) or not set(days) <= set(range(1, 8)):
        raise _invalid("The schedule lists each weekday (1 to 7) at most once.")
    if any(s.get(k) is not None and s[k] not in team.members for s in team.schedule for k in SLOTS):
        raise _invalid("Only members of the team can be on the schedule.")


def _slots(schedule) -> list[tuple]:
    """(weekday, working, outside) of the days that name someone."""
    rows = ((s["weekday"], *(s.get(k) for k in SLOTS)) for s in schedule)
    return sorted((r for r in rows if r[1:] != (None, None)), key=lambda r: r[0])


def _schedule_of(cur, team_ids: list[int]) -> dict[int, list[dict]]:
    found: dict[int, list[dict]] = {i: [] for i in team_ids}
    for row in da.team_schedule_rows(cur, team_ids):
        found[row["team_id"]].append({k: row[k] for k in ("weekday", *SLOTS)})
    return found


def save_team(cur, team: TeamInput, authz, *, remove_role: bool = False, source_ip: str | None = None) -> int:
    """Create (``team_id`` None) or replace one team; returns its id. ``remove_role`` also takes the team's role from the
    people this change removes from it."""
    _require(authz, "teams.manage")
    _check_fields(team)
    da.lock_teams(cur)
    if remove_role:
        identity.lock_administrators(cur)
    old, old_members, old_rules, old_schedule = None, {}, [], []
    if team.team_id is not None:
        old, old_members, old_rules = _load(cur, team.team_id, authz)
        old_schedule = _schedule_of(cur, [team.team_id])[team.team_id]
    if identity.role_access(cur, team.role_id) is None:
        raise _invalid("Choose an existing role as the team's authority.", "TEAM_ROLE_INVALID")
    same_role = old is not None and old["role_id"] == team.role_id
    if not same_role:
        identity.require_assignable_role(cur, authz, team.role_id)

    members = list(team.members)
    # Only people this change gives the role to must be active: a member disabled later must not block editing the team.
    new_people = set(members) - set(old_members) if same_role else set(members)
    for column in ("leader_user_id", "manager_user_id"):
        person = getattr(team, column)
        if person is not None and (old is None or old[column] != person):
            new_people.add(person)
    if new_people and {p["user_id"] for p in da.team_people(cur, sorted(new_people)) if p["active"]} != new_people:
        raise _invalid("Choose existing, active accounts.", "TEAM_PERSON_INVALID")

    rules = _resolve_rules(cur, team.rules)
    is_default = team.is_default
    if old and old["is_default"] and not is_default:
        raise TeamError(409, "DEFAULT_TEAM_REQUIRED", "Make another team the default instead.")
    if not is_default and authz.is_unrestricted and not any(t["is_default"] for t in da.team_rows(cur)):
        is_default = True
    if not _in_scope(authz, is_default, rules):
        raise TeamError(403, "TEAM_SCOPE_FORBIDDEN", "A team can only get buildings and systems inside your own scope.")

    values = dict(asdict(team), name=team.name.strip(), is_default=is_default)
    if is_default:
        da.clear_default_team(cur, team.team_id)
    team_id = team.team_id
    if team_id is None:
        team_id = da.insert_team(cur, values)
    else:
        da.update_team(cur, team_id, values)
    granted = {}
    for user_id in members:
        if same_role and user_id in old_members:
            granted[user_id] = old_members[user_id]
        else:
            granted[user_id] = identity.grant_role(cur, authz, user_id, team.role_id, team_id=team_id, source_ip=source_ip)
    da.set_team_members(cur, team_id, granted)
    da.set_team_rules(cur, team_id, rules)
    slots = _slots(team.schedule)
    da.set_team_schedule(cur, team_id, slots)

    if old is not None:
        leaving = [u for u, given in old_members.items() if given and not (same_role and u in granted)]
        _release_role(cur, authz, leaving, old["role_id"], team_id, remove_role, source_ip)

    changed = sorted(c for c in values if c != "team_id" and c not in ("members", "rules", "schedule")
                     and (old is None or old[c] != values[c]))
    if old is None or set(old_members) != set(members):
        changed = sorted(changed + ["members"])
    if old is None or set(_keys(old_rules)) != set(rules):
        changed = sorted(changed + ["rules"])
    if _slots(old_schedule) != slots:
        changed = sorted(changed + ["schedule"])
    identity.record_audit(cur, authz, action="team.created" if old is None else "team.updated", target_type="team",
                          target_id=team_id, detail={"team_id": team_id, "name": values["name"], "changed_fields": changed},
                          source_ip=source_ip)
    return team_id


def _release_role(cur, authz, user_ids: list[int], role_id: int, team_id: int, remove_role: bool,
                  source_ip: str | None) -> None:
    """For people who got ``role_id`` from the team they just left. shortcut: a role taken away and given again by hand
    still counts as the team's; record the grant's origin on user_roles if that ever matters."""
    for user_id in user_ids:
        if not da.pass_on_role_grant(cur, user_id, role_id) and remove_role:
            identity.revoke_role(cur, authz, user_id, role_id, team_id=team_id, source_ip=source_ip)


def update_team(cur, team_id: int, changes: dict, authz, *, remove_role: bool = False, source_ip: str | None = None) -> int:
    """Change only the given ``TeamInput`` fields of one team."""
    _require(authz, "teams.manage")
    da.lock_teams(cur)
    row, members, rules = _load(cur, team_id, authz)
    current = {k: row[k] for k in TeamInput.__dataclass_fields__ if k in row}
    current.update(team_id=team_id, members=list(members),
                   rules=[{k: r[k] for k in ("building_code", "system_type_code", "min_severity", "when")} for r in rules])
    # a member who is leaving drops off the stored schedule (that slot falls back to "on duty now")
    kept = set(changes.get("members", members))
    current["schedule"] = [{k: v if k == "weekday" or v in kept else None for k, v in day.items()}
                           for day in _schedule_of(cur, [team_id])[team_id]]
    return save_team(cur, TeamInput(**{**current, **changes, "team_id": team_id}), authz, remove_role=remove_role,
                     source_ip=source_ip)


def delete_team(cur, team_id: int, authz, *, remove_role: bool = False, source_ip: str | None = None) -> None:
    _require(authz, "teams.manage")
    da.lock_teams(cur)
    if remove_role:
        identity.lock_administrators(cur)
    row, members, _ = _load(cur, team_id, authz)
    if row["is_default"] and len(da.team_rows(cur)) > 1:
        raise TeamError(409, "DEFAULT_TEAM_REQUIRED", "Make another team the default before deleting this one.")
    if da.team_has_tickets(cur, team_id):
        raise TeamError(409, "TEAM_HAS_TICKETS", "A team with tickets cannot be deleted.")
    da.delete_team_row(cur, team_id)
    _release_role(cur, authz, [u for u, given in members.items() if given], row["role_id"], team_id, remove_role, source_ip)
    identity.record_audit(cur, authz, action="team.deleted", target_type="team", target_id=team_id,
                          detail={"team_id": team_id, "name": row["name"], "changed_fields": []}, source_ip=source_ip)


def _warnings(role, rules: list[dict], is_default: bool) -> list[dict]:
    """Warnings, not errors: the team is saved, but its role cannot do the work it is given."""
    out = []
    covered = bool(role.scopes) and all(role.allows_scope(r["building_id"], r["system_type_code"]) for r in rules)
    if is_default:   # it also catches every incident no rule matches
        covered = covered and role.allows_scope(None, None)
    if not role.allows("incidents.view") or not covered:
        out.append({"code": "ROLE_CANNOT_SEE_INCIDENTS",
                    "message": "The team's role cannot see all the incidents this team receives."})
    if not role.allows("incidents.resolve"):
        out.append({"code": "ROLE_CANNOT_RESOLVE_INCIDENTS",
                    "message": "The team's role cannot resolve incidents."})
    return out


def list_teams(cur, authz) -> list[dict]:
    _require(authz, "teams.manage")
    rows = da.team_rows(cur)
    ids = [r["team_id"] for r in rows]
    rules, members, schedules = _rules_of(cur, ids), _members_of(cur, ids), _schedule_of(cur, ids)
    rows = [r for r in rows if _in_scope(authz, r["is_default"], _keys(rules[r["team_id"]]))]
    wanted = {u for r in rows for u in members[r["team_id"]]}
    wanted |= {r[c] for r in rows for c in ("leader_user_id", "manager_user_id") if r[c] is not None}
    people = {p["user_id"]: {"user_id": p["user_id"], "name": p["display_name"], "email": p["email"]}
              for p in (da.team_people(cur, sorted(wanted)) if wanted else [])}
    out = []
    for row in rows:
        team_id = row["team_id"]
        out.append({**row,
                    "members": [people[u] for u in members[team_id] if u in people],
                    "leader": people.get(row["leader_user_id"]), "manager": people.get(row["manager_user_id"]),
                    "rules": [{k: r[k] for k in ("building_code", "system_type_code", "min_severity", "when")}
                              for r in rules[team_id]],
                    "schedule": schedules[team_id],
                    "warnings": _warnings(identity.role_access(cur, row["role_id"]), rules[team_id], row["is_default"])})
    return out


def list_roles(cur, authz) -> list[dict]:
    """The choices of the team form's authority field: a team manager need not manage roles."""
    _require(authz, "teams.manage")
    return identity.role_names(cur)


def list_options(cur, authz) -> dict:
    """The buildings and systems of the team form's rules, inside the caller's scope."""
    _require(authz, "teams.manage")
    return identity.scope_choices(cur, authz)


def search_people(cur, text: str, authz) -> list[dict]:
    """Name or email of active accounts, for the people fields: nothing but id, name and email leaves."""
    _require(authz, "teams.manage")
    _no_nul(text)
    text = text.strip()
    if not 2 <= len(text) <= 254:
        raise _invalid("Type at least 2 characters.", "SEARCH_TEXT_INVALID")
    pattern = "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    return [{"user_id": r["user_id"], "name": r["display_name"], "email": r["email"]}
            for r in da.search_active_people(cur, pattern, MAX_PEOPLE)]
