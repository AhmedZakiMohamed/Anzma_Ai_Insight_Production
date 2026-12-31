"""SQL of the ticket system (Tickets box; migrations 036, 037, 038). Cursor functions: the caller's cursor, no commit, plain data.
``user_roles`` is not touched here: roles are granted by the Identity box."""
from __future__ import annotations

_TEAM_COLUMNS = ("name", "helps_with", "role_id", "leader_user_id", "manager_user_id", "on_duty_user_id",
                 "urgent_hours", "normal_hours", "low_hours", "is_default", "notes", "escalate_after_hours")


def lock_teams(cur) -> None:
    """One team change at a time (the default team and the role clean-up read what they write)."""
    cur.execute("SELECT pg_advisory_xact_lock(hashtext('anzma_teams'))")


def team_rows(cur, team_id: int | None = None) -> list[dict]:
    where, params = ("", ()) if team_id is None else (" WHERE t.team_id=%s", (team_id,))
    cur.execute(f"""SELECT t.team_id, {", ".join("t." + c for c in _TEAM_COLUMNS)}, r.name AS role_name
                      FROM teams t JOIN roles r ON r.role_id = t.role_id{where}
                     ORDER BY lower(t.name), t.team_id""", params)
    return cur.fetchall()


def insert_team(cur, values: dict) -> int:
    cur.execute(f"""INSERT INTO teams({", ".join(_TEAM_COLUMNS)})
                    VALUES ({", ".join(["%s"] * len(_TEAM_COLUMNS))}) RETURNING team_id""",
                tuple(values[c] for c in _TEAM_COLUMNS))
    return cur.fetchone()["team_id"]


def update_team(cur, team_id: int, values: dict) -> None:
    cur.execute(f"UPDATE teams SET {', '.join(c + '=%s' for c in _TEAM_COLUMNS)} WHERE team_id=%s",
                tuple(values[c] for c in _TEAM_COLUMNS) + (team_id,))


def delete_team_row(cur, team_id: int) -> None:
    cur.execute("DELETE FROM teams WHERE team_id=%s", (team_id,))


def clear_default_team(cur, keep_team_id: int | None) -> None:
    cur.execute("UPDATE teams SET is_default=false WHERE is_default AND team_id IS DISTINCT FROM %s", (keep_team_id,))


def team_member_rows(cur, team_ids: list[int]) -> list[dict]:
    cur.execute("SELECT team_id, user_id, role_granted FROM team_members WHERE team_id=ANY(%s) ORDER BY team_id, user_id",
                (team_ids,))
    return cur.fetchall()


def set_team_members(cur, team_id: int, members: dict[int, bool]) -> None:
    """``members``: user_id -> whether this team gave that user its role."""
    cur.execute("DELETE FROM team_members WHERE team_id=%s", (team_id,))
    for user_id, role_granted in members.items():
        cur.execute("INSERT INTO team_members(team_id, user_id, role_granted) VALUES (%s,%s,%s)",
                    (team_id, user_id, role_granted))


def team_rule_rows(cur, team_ids: list[int]) -> list[dict]:
    cur.execute("""SELECT r.team_id, r.building_id, b.building_code, r.system_type_code, r.min_severity,
                          r.applies_when AS "when"
                     FROM team_rules r LEFT JOIN buildings b ON b.building_id = r.building_id
                    WHERE r.team_id=ANY(%s)
                    ORDER BY r.team_id, b.building_code NULLS FIRST, r.system_type_code NULLS FIRST""", (team_ids,))
    return cur.fetchall()


def set_team_rules(cur, team_id: int, rules: list[tuple]) -> None:
    """``rules``: (building_id | None, system_type_code | None, min_severity, when)."""
    cur.execute("DELETE FROM team_rules WHERE team_id=%s", (team_id,))
    for building_id, system_code, severity, when in rules:
        cur.execute("INSERT INTO team_rules(team_id, building_id, system_type_code, min_severity, applies_when) "
                    "VALUES (%s,%s,%s,%s,%s)", (team_id, building_id, system_code, severity, when))


def team_schedule_rows(cur, team_ids: list[int]) -> list[dict]:
    cur.execute("""SELECT team_id, weekday, working_user_id, outside_user_id FROM team_schedule
                    WHERE team_id=ANY(%s) ORDER BY team_id, weekday""", (team_ids,))
    return cur.fetchall()


def set_team_schedule(cur, team_id: int, slots: list[tuple]) -> None:
    """``slots``: (weekday, working_user_id | None, outside_user_id | None)."""
    cur.execute("DELETE FROM team_schedule WHERE team_id=%s", (team_id,))
    for slot in slots:
        cur.execute("INSERT INTO team_schedule(team_id, weekday, working_user_id, outside_user_id) VALUES (%s,%s,%s,%s)",
                    (team_id, *slot))


def building_schedule_rows(cur, building_ids: list[int] | None = None) -> list[dict]:
    """The working hours of the given buildings (None = all)."""
    cur.execute("""SELECT building_id, building_code, timezone, work_start_local, work_end_local, non_working_weekdays
                     FROM buildings WHERE %(ids)s::bigint[] IS NULL OR building_id = ANY(%(ids)s)
                    ORDER BY building_code""", {"ids": building_ids})
    return cur.fetchall()


def team_people(cur, user_ids: list[int]) -> list[dict]:
    cur.execute("""SELECT user_id, display_name, email,
                          (status='active' AND (expires_at IS NULL OR expires_at > now())) AS active
                     FROM users WHERE user_id=ANY(%s)""", (user_ids,))
    return cur.fetchall()


def building_ids_by_code(cur, codes: list[str]) -> dict[str, int]:
    cur.execute("SELECT building_id, building_code FROM buildings WHERE building_code=ANY(%s)", (codes,))
    return {row["building_code"]: row["building_id"] for row in cur.fetchall()}


def known_system_codes(cur, codes: list[str]) -> set[str]:
    cur.execute("SELECT code FROM system_types WHERE code=ANY(%s)", (codes,))
    return {row["code"] for row in cur.fetchall()}


def pass_on_role_grant(cur, user_id: int, role_id: int) -> bool:
    """Hand a team-given role over to the other teams of that role the user is in; False = no team keeps them."""
    cur.execute("""UPDATE team_members m SET role_granted=true FROM teams t
                    WHERE m.team_id=t.team_id AND m.user_id=%s AND t.role_id=%s RETURNING m.team_id""", (user_id, role_id))
    return bool(cur.fetchall())


def search_active_people(cur, pattern: str, limit: int) -> list[dict]:
    """``pattern`` is an ILIKE pattern whose user text the caller already escaped."""
    cur.execute("""SELECT user_id, display_name, email FROM users
                    WHERE status='active' AND (expires_at IS NULL OR expires_at > now())
                      AND (display_name ILIKE %s OR email ILIKE %s)
                    ORDER BY lower(display_name), user_id LIMIT %s""", (pattern, pattern, limit))
    return cur.fetchall()


# ---- tickets -----------------------------------------------------------------------------------------------------------------
_ACTIVE_USER = "SELECT user_id FROM users WHERE user_id={} AND status='active' AND (expires_at IS NULL OR expires_at > now())"
_TICKET_COLUMNS = ("title", "kind", "status", "priority", "incident_id", "building_id", "system_type_code", "equipment",
                   "team_id", "owner_user_id", "created_by", "due_at", "notes", "reason", "resolved_by", "resolved_at",
                   "solution_approved_by", "solution_approved_at",
                   "validated_by", "validated_at", "validation")


def ticket_rows(cur, user_id: int | None, ticket_id: int | None = None, incident_id: int | None = None) -> list[dict]:
    """Newest first. ``owner_user_id`` is the effective owner: the stored one while active, else the team leader.
    ``is_member`` / ``is_helper`` describe ``user_id``."""
    cur.execute(f"""SELECT t.ticket_id, t.title, t.kind, t.status, t.priority, t.incident_id, t.building_id, b.building_code,
                           t.system_type_code, t.equipment, t.team_id, tm.name AS team_name, tm.leader_user_id,
                           tm.manager_user_id, tm.escalate_after_hours, t.escalated_at, t.created_by, t.created_at, t.due_at, t.notes, t.reason, t.resolved_by,
                           t.resolved_at, t.solution_approved_at, t.validation, t.validated_by, o.user_id AS owner_user_id, o.display_name AS owner_name, o.email AS owner_email,
                           EXISTS (SELECT 1 FROM team_members m WHERE m.team_id=t.team_id AND m.user_id=%(u)s) AS is_member,
                           EXISTS (SELECT 1 FROM ticket_helpers h WHERE h.ticket_id=t.ticket_id AND h.user_id=%(u)s) AS is_helper,
                           EXISTS (SELECT 1 FROM ticket_history p WHERE p.ticket_id=t.ticket_id AND p.actor_user_id=%(u)s
                                      AND p.action IN ('handed_over','sent_back','moved_team')) AS handed_on,
                           b.timezone AS building_timezone, i.created_at AS incident_at,
                           EXISTS (SELECT 1 FROM ticket_emails e
                                    WHERE e.ticket_id=t.ticket_id AND e.status IN ('unsent','failed')) AS email_not_sent
                      FROM tickets t
                      LEFT JOIN incidents i ON i.incident_id = t.incident_id
                      JOIN teams tm USING (team_id)
                      JOIN buildings b ON b.building_id = t.building_id
                      LEFT JOIN users o ON o.user_id = COALESCE(({_ACTIVE_USER.format("t.owner_user_id")}),
                                                                ({_ACTIVE_USER.format("tm.leader_user_id")}))
                     WHERE (%(t)s::bigint IS NULL OR t.ticket_id=%(t)s)
                       AND (%(i)s::bigint IS NULL OR t.incident_id=%(i)s)
                     ORDER BY t.ticket_id DESC""", {"u": user_id, "t": ticket_id, "i": incident_id})
    return cur.fetchall()


def lock_ticket(cur, ticket_id: int) -> None:
    cur.execute("SELECT 1 FROM tickets WHERE ticket_id=%s FOR UPDATE", (ticket_id,))


def open_ticket_id(cur, incident_id: int) -> int | None:
    cur.execute("SELECT ticket_id FROM tickets WHERE incident_id=%s AND status<>'resolved'", (incident_id,))
    row = cur.fetchone()
    return row["ticket_id"] if row else None


def insert_ticket(cur, values: dict) -> int | None:
    """None when the incident already has a ticket (two runs at once)."""
    columns = [c for c in _TICKET_COLUMNS if c in values]
    cur.execute(f"""INSERT INTO tickets({", ".join(columns)}) VALUES ({", ".join(["%s"] * len(columns))})
                    ON CONFLICT (incident_id) WHERE incident_id IS NOT NULL DO NOTHING RETURNING ticket_id""",
                tuple(values[c] for c in columns))
    row = cur.fetchone()
    return row["ticket_id"] if row else None


def update_ticket(cur, ticket_id: int, values: dict) -> None:
    columns = [c for c in _TICKET_COLUMNS if c in values]
    cur.execute(f"UPDATE tickets SET {', '.join(c + '=%s' for c in columns)} WHERE ticket_id=%s",
                tuple(values[c] for c in columns) + (ticket_id,))


def mark_ticket_escalated(cur, ticket_id: int, now) -> bool:
    """False when it was already escalated or is resolved."""
    cur.execute("""UPDATE tickets SET escalated_at=%s
                    WHERE ticket_id=%s AND escalated_at IS NULL AND status<>'resolved' RETURNING ticket_id""", (now, ticket_id))
    return cur.fetchone() is not None


def ticket_helper_rows(cur, ticket_id: int) -> list[dict]:
    cur.execute("""SELECT u.user_id, u.display_name, u.email FROM ticket_helpers h JOIN users u USING (user_id)
                    WHERE h.ticket_id=%s ORDER BY lower(u.display_name), u.user_id""", (ticket_id,))
    return cur.fetchall()


def set_ticket_helpers(cur, ticket_id: int, user_ids: list[int]) -> None:
    cur.execute("DELETE FROM ticket_helpers WHERE ticket_id=%s", (ticket_id,))
    for user_id in user_ids:
        cur.execute("INSERT INTO ticket_helpers(ticket_id, user_id) VALUES (%s,%s)", (ticket_id, user_id))


def ticket_message_rows(cur, ticket_id: int) -> list[dict]:
    cur.execute("""SELECT m.message_id AS id, m.kind, m.text, m.created_at, u.user_id, u.display_name, u.email
                     FROM ticket_messages m LEFT JOIN users u ON u.user_id = m.author_user_id
                    WHERE m.ticket_id=%s ORDER BY m.message_id""", (ticket_id,))
    return cur.fetchall()


def insert_ticket_message(cur, ticket_id: int, kind: str, text: str, author_user_id: int) -> None:
    cur.execute("INSERT INTO ticket_messages(ticket_id, kind, text, author_user_id) VALUES (%s,%s,%s,%s)",
                (ticket_id, kind, text, author_user_id))


def ticket_history_rows(cur, ticket_id: int) -> list[dict]:
    cur.execute("""SELECT h.history_id AS id, h.action, h.detail, h.created_at, u.user_id, u.display_name, u.email
                     FROM ticket_history h LEFT JOIN users u ON u.user_id = h.actor_user_id
                    WHERE h.ticket_id=%s ORDER BY h.history_id""", (ticket_id,))
    return cur.fetchall()


def insert_ticket_history(cur, ticket_id: int, action: str, detail: str, actor_user_id: int | None) -> None:
    cur.execute("INSERT INTO ticket_history(ticket_id, action, detail, actor_user_id) VALUES (%s,%s,%s,%s)",
                (ticket_id, action, detail, actor_user_id))


def incidents_without_ticket(cur) -> list[dict]:
    """Unresolved incidents with no ticket, created since the first team was (older ones never get one; no team, none).
    ``system_type_code`` is NULL when the incident's alerts span more than one system."""
    cur.execute("""SELECT i.incident_id, i.title, i.severity, l.building_id,
                          CASE WHEN count(DISTINCT st.code) = 1 THEN min(st.code) END AS system_type_code,
                          left(string_agg(DISTINCT a.name, ', '), 200) AS equipment
                     FROM incidents i
                     JOIN locations l USING (location_id)
                     LEFT JOIN alerts al ON al.incident_id = i.incident_id
                     LEFT JOIN assets a ON a.asset_id = al.asset_id
                     LEFT JOIN system_types st ON st.system_type_id = a.system_type_id
                    WHERE i.status <> 'resolved'
                      AND i.created_at >= (SELECT min(created_at) FROM teams)
                      AND NOT EXISTS (SELECT 1 FROM tickets t WHERE t.incident_id = i.incident_id)
                    GROUP BY i.incident_id, l.building_id
                    ORDER BY i.incident_id""")
    return cur.fetchall()


def outgrown_ticket_rows(cur) -> list[dict]:
    """Open incident tickets whose incident is now more severe than their priority."""
    cur.execute("""SELECT t.ticket_id, t.team_id, t.created_at, t.due_at, i.severity
                     FROM tickets t JOIN incidents i USING (incident_id)
                    WHERE t.status <> 'resolved'
                      AND ((i.severity = 'critical' AND t.priority <> 'urgent')
                        OR (i.severity = 'warning' AND t.priority = 'low'))
                      FOR UPDATE OF t""")
    return cur.fetchall()


def waiting_incident_ticket_ids(cur) -> list[int]:
    cur.execute("SELECT ticket_id FROM tickets WHERE status='waiting' AND incident_id IS NOT NULL ORDER BY ticket_id")
    return [r["ticket_id"] for r in cur.fetchall()]


def incident_recovery_rows(cur, incident_id: int) -> list[dict]:
    """Each alert of the incident with the latest camera or link event of its asset since it started (None: no such event)."""
    cur.execute("""SELECT al.rule_id,
                          (SELECT upper(et.name) FROM event_records e JOIN event_types et USING (event_type_id)
                            WHERE e.asset_id = al.asset_id AND e.ts >= al.first_ts
                              AND upper(et.name) IN ('CAMERA_OFFLINE','CAMERA_ONLINE','LINK_DOWN','LINK_UP')
                            ORDER BY e.ts DESC LIMIT 1) AS latest
                     FROM alerts al WHERE al.incident_id=%s""", (incident_id,))
    return cur.fetchall()


def begin_read_only(cur) -> None:
    """First statement of a transaction that may only read: the database then refuses any write in it."""
    cur.execute("SET TRANSACTION READ ONLY")


def incident_alert_scopes(cur, *, incident_id: int | None = None, alert_id: int | None = None) -> list[dict]:
    """The building and system of every alert of one incident, given by its id or by one of its alerts."""
    cur.execute("""SELECT DISTINCT al.incident_id, l.building_id, st.code AS system_type_code
                     FROM alerts al JOIN assets a USING (asset_id)
                     JOIN system_types st USING (system_type_id)
                     JOIN locations l ON l.location_id = a.location_id
                    WHERE al.incident_id = COALESCE(%s::bigint, (SELECT incident_id FROM alerts WHERE alert_id=%s::bigint))""",
                (incident_id, alert_id))
    return cur.fetchall()


def team_has_tickets(cur, team_id: int) -> bool:
    cur.execute("SELECT EXISTS (SELECT 1 FROM tickets WHERE team_id=%s) AS found", (team_id,))
    return cur.fetchone()["found"]


# ---- email outbox ------------------------------------------------------------------------------------------------------------
def insert_ticket_email(cur, ticket_id: int, kind: str, recipient_user_id: int, event: str, note: str,
                        actor_user_id: int | None, now) -> None:
    cur.execute("""INSERT INTO ticket_emails(ticket_id, kind, recipient_user_id, event, note, actor_user_id, created_at)
                   VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT ON CONSTRAINT uq_ticket_emails DO NOTHING""",
                (ticket_id, kind, recipient_user_id, event, note, actor_user_id, now))


def pending_ticket_emails(cur, limit: int = 100) -> list[dict]:
    cur.execute("""SELECT email_id, attempts FROM ticket_emails WHERE status IN ('pending','unsent')
                    ORDER BY email_id LIMIT %s""", (limit,))
    return cur.fetchall()


def claim_ticket_email(cur, email_id: int, attempts: int) -> dict | None:
    """Locks the row until commit. None when another tick holds it, or already tried it (``attempts`` moved on)."""
    cur.execute("""SELECT email_id, ticket_id, kind, recipient_user_id, note, actor_user_id, created_at FROM ticket_emails
                    WHERE email_id=%s AND attempts=%s AND status IN ('pending','unsent')
                      FOR UPDATE SKIP LOCKED""", (email_id, attempts))
    return cur.fetchone()


def finish_ticket_email(cur, email_id: int, status: str, attempts: int, sent_at=None) -> None:
    cur.execute("UPDATE ticket_emails SET status=%s, attempts=%s, sent_at=%s WHERE email_id=%s",
                (status, attempts, sent_at, email_id))


def block_ticket_emails(cur) -> None:
    """No mail settings: show "not sent" without using an attempt."""
    cur.execute("UPDATE ticket_emails SET status='unsent' WHERE status='pending'")


# ---- first-time setup and the safety net ---------------------------------------------------------------------------------------
def administrator_ids(cur) -> list[int]:
    cur.execute("""SELECT DISTINCT u.user_id FROM users u JOIN user_roles ur ON ur.user_id = u.user_id
                     JOIN roles r ON r.role_id = ur.role_id
                    WHERE r.is_system AND r.name = 'Administrator' AND u.status = 'active' AND NOT u.is_vendor
                      AND (u.expires_at IS NULL OR u.expires_at > now())
                    ORDER BY u.user_id""")
    return [r["user_id"] for r in cur.fetchall()]


def setup_counts(cur) -> dict:
    """Roles other than the Administrator that can work tickets, and the active people who hold one."""
    cur.execute("""SELECT count(DISTINCT r.role_id) AS roles, count(DISTINCT u.user_id) AS people
                     FROM roles r JOIN role_permissions rp ON rp.role_id = r.role_id AND rp.permission_code = 'tickets.work'
                     LEFT JOIN user_roles ur ON ur.role_id = r.role_id
                     LEFT JOIN users u ON u.user_id = ur.user_id AND u.status = 'active'
                                      AND (u.expires_at IS NULL OR u.expires_at > now())
                    WHERE NOT (r.is_system AND r.name = 'Administrator')""")
    return cur.fetchone()


def equipment_systems(cur) -> list[dict]:
    """Each building and system that has equipment."""
    cur.execute("""SELECT DISTINCT l.building_id, b.building_code, st.code AS system_type_code
                     FROM assets a JOIN locations l ON l.location_id = a.location_id
                     JOIN buildings b ON b.building_id = l.building_id
                     JOIN system_types st ON st.system_type_id = a.system_type_id
                    ORDER BY b.building_code, st.code""")
    return cur.fetchall()
