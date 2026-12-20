"""Dashboard sharing (Phase 3): who may open or change a dashboard, share recipients, grants, defaults and audit.

Rules (owner decisions D1 to D9, 2026-12-20):
* A dashboard has one owner. Others get access only through a grant to a user or to a role: ``view`` opens it, ``edit``
  also changes its layout. Rename, delete, reset and sharing stay with the owner (D6).
* Access is worked out per request, so removing a grant, a role or a permission takes effect at once.
* Sharing never grants data: every widget is still loaded and filtered with the VIEWING user's permissions and scope.
* ``edit`` is capped at ``view`` for someone who does not hold ``dashboard.customize``.
"""
from __future__ import annotations

import threading
import time

import json
from typing import Any, Literal

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from app.boxes.identity.api import Authorization

MAX_GRANTS = 50          # recipients per dashboard
TARGET_LIMIT = 20        # rows returned by one share-target search
RANK = {"view": 1, "edit": 2, "owner": 3}


class GrantIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    grantee_type: Literal["user", "role"]
    grantee_id: int = Field(ge=1, le=2**63 - 1)
    access: Literal["view", "edit"]


class GrantsReplace(BaseModel):
    """The complete list of recipients. Whoever is not listed loses access."""
    model_config = ConfigDict(extra="forbid")
    grants: list[GrantIn] = Field(max_length=MAX_GRANTS)


# ---- access resolution ------------------------------------------------------------------------------------------------
SELECT_DASHBOARD = """SELECT d.dashboard_id, d.name, d.description, d.is_default, d.layout_json, d.created_at, d.updated_at,
                             d.version, d.owner_user_id, u.display_name AS owner_name,
                             (SELECT count(*) FROM dashboard_grants g WHERE g.dashboard_id=d.dashboard_id) AS shared_with_count
                        FROM dashboards d JOIN users u ON u.user_id=d.owner_user_id"""

_GRANT_ACCESS = """SELECT g.access FROM dashboard_grants g
                    WHERE g.dashboard_id=%s
                      AND (g.grantee_user_id=%s OR g.grantee_role_id IN (SELECT role_id FROM user_roles WHERE user_id=%s))"""


def access_for(cur, authz: Authorization, dashboard_id: int, owner_user_id: int) -> str | None:
    """``owner``, ``edit``, ``view`` or None. The best of the caller's user grant and role grants."""
    if owner_user_id == authz.user_id:
        return "owner"
    cur.execute(_GRANT_ACCESS, (dashboard_id, authz.user_id, authz.user_id))
    levels = [row["access"] for row in cur.fetchall()]
    if not levels:
        return None
    best = max(levels, key=lambda a: RANK[a])
    if best == "edit" and not authz.allows("dashboard.customize"):
        return "view"   # an edit grant never outranks the caller's own permissions
    return best


def load(cur, authz: Authorization, dashboard_id: int, *, need: str = "view", lock: bool = False,
         owner_only_message: str = "Only the owner can do this.") -> tuple[dict[str, Any], str]:
    """The dashboard and the caller's access. A dashboard the caller cannot open, or a missing one, is the same 404
    (existence is never revealed). Someone who can open it but lacks ``need`` gets a 403."""
    cur.execute(SELECT_DASHBOARD + " WHERE d.dashboard_id=%s" + (" FOR UPDATE OF d" if lock else ""), (dashboard_id,))
    row = cur.fetchone()
    access = access_for(cur, authz, dashboard_id, row["owner_user_id"]) if row else None
    if row is None or access is None:
        raise HTTPException(404, "Dashboard not found.")
    if RANK[access] < RANK[need]:
        if need == "edit":
            raise HTTPException(403, "You have view-only access to this dashboard.")
        raise HTTPException(403, owner_only_message)
    return row, access


def listing(cur, authz: Authorization) -> tuple[list[dict[str, Any]], int | None]:
    """Every dashboard the caller can open (own and shared), each with the caller's access, and the caller's default id."""
    cur.execute(SELECT_DASHBOARD + """ WHERE d.owner_user_id=%s
                      OR EXISTS (SELECT 1 FROM dashboard_grants g WHERE g.dashboard_id=d.dashboard_id
                                  AND (g.grantee_user_id=%s
                                       OR g.grantee_role_id IN (SELECT role_id FROM user_roles WHERE user_id=%s)))""",
                (authz.user_id, authz.user_id, authz.user_id))
    rows = cur.fetchall()
    cur.execute("SELECT dashboard_id, grantee_user_id, grantee_role_id, access FROM dashboard_grants "
                "WHERE dashboard_id = ANY(%s)", ([r["dashboard_id"] for r in rows if r["owner_user_id"] != authz.user_id],))
    grants = cur.fetchall()
    cur.execute("SELECT role_id FROM user_roles WHERE user_id=%s", (authz.user_id,))
    my_roles = {r["role_id"] for r in cur.fetchall()}
    best: dict[int, str] = {}
    for g in grants:
        if g["grantee_user_id"] == authz.user_id or g["grantee_role_id"] in my_roles:
            if RANK[g["access"]] > RANK.get(best.get(g["dashboard_id"], ""), 0):
                best[g["dashboard_id"]] = g["access"]
    can_edit = authz.allows("dashboard.customize")
    for row in rows:
        if row["owner_user_id"] == authz.user_id:
            row["access"] = "owner"
        else:
            level = best.get(row["dashboard_id"], "view")
            row["access"] = "view" if level == "edit" and not can_edit else level
    cur.execute("SELECT default_dashboard_id FROM dashboard_user_prefs WHERE user_id=%s", (authz.user_id,))
    pref = cur.fetchone()
    ids = {r["dashboard_id"] for r in rows}
    if pref and pref["default_dashboard_id"] in ids:
        default_id: int | None = pref["default_dashboard_id"]
    else:   # no (valid) preference: the owner flag decides, as in Phase 1 and 2
        default_id = next((r["dashboard_id"] for r in rows
                           if r["owner_user_id"] == authz.user_id and r["is_default"]), None)
    for row in rows:
        row["effective_default"] = row["dashboard_id"] == default_id
    rows.sort(key=lambda r: (not r["effective_default"], r["access"] != "owner", -r["updated_at"].timestamp(), r["dashboard_id"]))
    return rows, default_id


# ---- audit ------------------------------------------------------------------------------------------------------------
def reject_hidden_content(conn, cur, authz: Authorization, request: Request | None, row: dict[str, Any], hidden: int,
                          filters_hidden: bool, attempted: str) -> None:
    """Decision D5 (2026-12-21): a save that would silently remove content the saver cannot see is refused for EVERYONE, owner
    or editor, with 409 DASHBOARD_HIDDEN_CONTENT. The refusal is audited and committed first (the request itself rolls back)."""
    audit(cur, authz, request, "dashboard.save_rejected_hidden_content", row["dashboard_id"],
          {"dashboard_id": row["dashboard_id"], "dashboard_name": row["name"], "hidden_widgets": hidden,
           "hidden_filters": filters_hidden, "attempted": attempted, "owner_user_id": row["owner_user_id"]})
    conn.commit()
    raise HTTPException(409, detail={
        "code": "DASHBOARD_HIDDEN_CONTENT",
        "message": "This dashboard has content you cannot see, so saving it would remove that content. Nothing was changed. "
                   "Save your own copy, or ask someone who can see everything on it to make the change.",
        "current_version": row["version"]})


def audit_reset_if_shared(cur, authz: Authorization, request: Request | None, row: dict[str, Any], new_layout: dict[str, Any]) -> None:
    """A reset replaces the whole layout, including anything editors added, so on a dashboard that has recipients it leaves a
    ``dashboard.reset`` audit row with the widget count before and after."""
    if not has_grants(cur, row["dashboard_id"]):
        return
    before = row["layout_json"].get("widgets", []) if isinstance(row["layout_json"], dict) else []
    audit(cur, authz, request, "dashboard.reset", row["dashboard_id"],
          {"dashboard_id": row["dashboard_id"], "dashboard_name": row["name"], "version_before": row["version"],
           "widgets_before": len(before), "widgets_after": len(new_layout.get("widgets", [])),
           "recipients": len(grants_of(cur, row["dashboard_id"]))})


def audit(cur, authz: Authorization, request: Request | None, action: str, dashboard_id: int, detail: dict[str, Any]) -> None:
    ip = request.client.host if request is not None and request.client else None
    cur.execute("""INSERT INTO audit_log (actor_user_id, actor_email, action, target_type, target_id, detail, source_ip)
                   VALUES (%s,%s,%s,'dashboard',%s,%s::jsonb,%s)""",
                (authz.user_id, authz.email, action, str(dashboard_id), json.dumps(detail, default=str), ip))


# ---- share recipients -------------------------------------------------------------------------------------------------
def _like(q: str | None) -> str | None:
    q = (q or "").strip()
    if not q:
        return None
    return "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


SEARCH_PER_MINUTE = 30   # share-target searches per user per minute: slows scraping of the user directory
_searches: dict[int, list[float]] = {}
_searches_lock = threading.Lock()


def throttle_search(user_id: int) -> None:
    now = time.monotonic()
    with _searches_lock:
        recent = [t for t in _searches.get(user_id, []) if now - t < 60]
        if len(recent) >= SEARCH_PER_MINUTE:
            _searches[user_id] = recent
            raise HTTPException(429, "Too many searches. Wait a moment and try again.", headers={"Retry-After": "10"})
        recent.append(now)
        _searches[user_id] = recent


def has_grants(cur, dashboard_id: int) -> bool:
    cur.execute("SELECT 1 FROM dashboard_grants WHERE dashboard_id=%s LIMIT 1", (dashboard_id,))
    return cur.fetchone() is not None


MIN_QUERY = 2   # a search needs at least this many characters: the directory is never listed


def share_targets(cur, authz: Authorization, q: str | None = None, *, only_ids: tuple[set[int], set[int]] | None = None
                  ) -> dict[str, list[dict[str, Any]]]:
    """Who the caller may share with (owner decision D2, 2026-12-21): any ACTIVE user other than themselves, and any ordinary
    role (not a personal role, not the system Administrator role), found by a search of at least MIN_QUERY characters. Users come back with their display name and work
    email only; roles with their name only, never their members, scope or permissions. Nothing is listed without a query.
    ``only_ids`` re-checks specific ids when a grant is saved (no search text is needed for that)."""
    like = _like(q) if q is not None and len(q.strip()) >= MIN_QUERY else None
    if only_ids is None and like is None:
        return {"users": [], "roles": []}
    ids_u = list(only_ids[0]) if only_ids else None
    ids_r = list(only_ids[1]) if only_ids else None
    cur.execute("""SELECT u.user_id, u.display_name, u.email FROM users u
                    WHERE u.status='active' AND u.user_id<>%s
                      AND (%s::text IS NULL OR u.display_name ILIKE %s OR u.email ILIKE %s)
                      AND (%s::bigint[] IS NULL OR u.user_id = ANY(%s))
                    ORDER BY lower(u.display_name), u.user_id LIMIT %s""",
                (authz.user_id, like, like, like, ids_u, ids_u, TARGET_LIMIT if ids_u is None else None))
    users = cur.fetchall()
    cur.execute("""SELECT r.role_id, r.name FROM roles r
                    WHERE r.personal_user_id IS NULL
                      AND NOT (r.is_system AND r.name='Administrator')   -- the Administrator ROLE is not a share target (people who are administrators still are)
                      AND (%s::text IS NULL OR r.name ILIKE %s)
                      AND (%s::bigint[] IS NULL OR r.role_id = ANY(%s))
                    ORDER BY lower(r.name), r.role_id LIMIT %s""",
                (like, like, ids_r, ids_r, TARGET_LIMIT if ids_r is None else None))
    return {"users": users, "roles": cur.fetchall()}


def grants_of(cur, dashboard_id: int) -> list[dict[str, Any]]:
    cur.execute("""SELECT g.grant_id, g.grantee_user_id, g.grantee_role_id, g.access, g.created_at,
                          u.display_name AS user_name, u.email AS user_email, r.name AS role_name
                     FROM dashboard_grants g
                     LEFT JOIN users u ON u.user_id=g.grantee_user_id
                     LEFT JOIN roles r ON r.role_id=g.grantee_role_id
                    WHERE g.dashboard_id=%s
                    ORDER BY (g.grantee_role_id IS NULL), lower(COALESCE(r.name, u.display_name)), g.grant_id""", (dashboard_id,))
    return [{"grant_id": g["grant_id"],
             "grantee_type": "user" if g["grantee_user_id"] is not None else "role",
             "grantee_id": g["grantee_user_id"] if g["grantee_user_id"] is not None else g["grantee_role_id"],
             "name": g["user_name"] if g["grantee_user_id"] is not None else g["role_name"],
             "email": g["user_email"], "access": g["access"], "created_at": g["created_at"].isoformat()}
            for g in cur.fetchall()]


def replace_grants(cur, authz: Authorization, request: Request | None, row: dict[str, Any],
                   wanted: list[GrantIn]) -> list[dict[str, Any]]:
    """Make the dashboard's recipients exactly ``wanted`` and audit what changed. A recipient who is already there and is
    left unchanged is never re-checked (so a user who was disabled later does not block saving the rest of the list); a NEW or
    CHANGED recipient must be an active user or an ordinary role."""
    dashboard_id = row["dashboard_id"]
    seen: set[tuple[str, int]] = set()
    for g in wanted:
        key = (g.grantee_type, g.grantee_id)
        if key in seen:
            raise HTTPException(422, "Each person or role can be listed only once.")
        seen.add(key)
        if g.grantee_type == "user" and g.grantee_id == authz.user_id:
            raise HTTPException(422, "You already own this dashboard.")
    current = {("user" if g["grantee_user_id"] is not None else "role",
                g["grantee_user_id"] if g["grantee_user_id"] is not None else g["grantee_role_id"]): g
               for g in _raw_grants(cur, dashboard_id)}
    new_or_changed = [g for g in wanted if (g.grantee_type, g.grantee_id) not in current
                      or current[(g.grantee_type, g.grantee_id)]["access"] != g.access]
    need_users = {g.grantee_id for g in new_or_changed if g.grantee_type == "user"}
    need_roles = {g.grantee_id for g in new_or_changed if g.grantee_type == "role"}
    if need_users or need_roles:
        ok = share_targets(cur, authz, only_ids=(need_users or {-1}, need_roles or {-1}))
        if need_users - {u["user_id"] for u in ok["users"]} or need_roles - {r["role_id"] for r in ok["roles"]}:
            raise HTTPException(422, "Some people or roles are not available to share with.")
    labels = _labels(cur, {g.grantee_id for g in wanted if g.grantee_type == "user"} | {k[1] for k in current if k[0] == "user"},
                     {g.grantee_id for g in wanted if g.grantee_type == "role"} | {k[1] for k in current if k[0] == "role"})
    added, changed, removed = [], [], []
    wanted_keys = {(g.grantee_type, g.grantee_id): g for g in wanted}
    for key, old in current.items():
        if key not in wanted_keys:
            removed.append({"type": key[0], "id": key[1], "name": labels.get(key), "access": old["access"]})
            cur.execute("DELETE FROM dashboard_grants WHERE grant_id=%s", (old["grant_id"],))
    for key, g in wanted_keys.items():
        item = {"type": key[0], "id": key[1], "name": labels.get(key), "access": g.access}
        if key not in current:
            added.append(item)
            cur.execute("""INSERT INTO dashboard_grants(dashboard_id, grantee_user_id, grantee_role_id, access, granted_by)
                           VALUES (%s,%s,%s,%s,%s)""",
                        (dashboard_id, key[1] if key[0] == "user" else None, key[1] if key[0] == "role" else None,
                         g.access, authz.user_id))
        elif current[key]["access"] != g.access:
            changed.append({**item, "previous_access": current[key]["access"]})
            cur.execute("UPDATE dashboard_grants SET access=%s, granted_by=%s, updated_at=now() WHERE grant_id=%s",
                        (g.access, authz.user_id, current[key]["grant_id"]))
    base = {"dashboard_id": dashboard_id, "dashboard_name": row["name"]}
    for action, items in (("dashboard.shared", added), ("dashboard.access_changed", changed), ("dashboard.unshared", removed)):
        if items:
            audit(cur, authz, request, action, dashboard_id, {**base, "recipients": items})
    return grants_of(cur, dashboard_id)


def _raw_grants(cur, dashboard_id: int) -> list[dict[str, Any]]:
    cur.execute("SELECT grant_id, grantee_user_id, grantee_role_id, access FROM dashboard_grants WHERE dashboard_id=%s FOR UPDATE",
                (dashboard_id,))
    return cur.fetchall()


def _labels(cur, user_ids: set[int], role_ids: set[int]) -> dict[tuple[str, int], str]:
    out: dict[tuple[str, int], str] = {}
    if user_ids:
        cur.execute("SELECT user_id, display_name FROM users WHERE user_id = ANY(%s)", (list(user_ids),))
        out.update({("user", r["user_id"]): r["display_name"] for r in cur.fetchall()})
    if role_ids:
        cur.execute("SELECT role_id, name FROM roles WHERE role_id = ANY(%s)", (list(role_ids),))
        out.update({("role", r["role_id"]): r["name"] for r in cur.fetchall()})
    return out
