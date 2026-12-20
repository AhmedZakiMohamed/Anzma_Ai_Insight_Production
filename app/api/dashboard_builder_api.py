"""Versioned, server-validated dashboard layout and widget APIs."""
from __future__ import annotations

import json
import re
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from app.api import dashboard_sharing as sharing
from app.api.response_models import (
    DashboardDefaultLayoutResponse, DashboardDeleteResponse, DashboardDetailResponse, DashboardGrantsResponse,
    DashboardLayoutResponse, DashboardListResponse, DashboardShareTargetsResponse, DashboardWidgetsResponse,
)
from app.boxes.identity.api import Authorization, Scope

ANALYTICS_SYSTEMS = frozenset({"ACCESS_CONTROL", "NETWORKING", "CCTV"})


INSTANCE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class WidgetSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    widget_id: str = Field(min_length=1, max_length=64)
    # Version 2 only: names this placement, so the same widget type can appear more than once. Version 1 has none
    # (the widget type was its identity); reading a version 1 layout sets it to the widget type.
    instance_id: str | None = Field(default=None, max_length=64)
    x: int = Field(ge=0, le=11, strict=True)
    y: int = Field(ge=0, le=1000, strict=True)
    w: int = Field(ge=1, le=12, strict=True)
    h: int = Field(ge=1, le=20, strict=True)
    config: dict[str, Any] = Field(default_factory=dict)


class LayoutFilters(BaseModel):
    """Version 2: a dashboard's own saved filters. Every key is optional (absent = no saved choice)."""
    model_config = ConfigDict(extra="forbid")
    hours: int | None = Field(default=None, strict=True)
    building_code: str | None = Field(default=None, max_length=64)
    system_type: str | None = Field(default=None, max_length=32)


class DashboardLayout(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: Literal[1, 2] = 1
    theme: Literal["system", "light", "dark"] = "system"
    widgets: list[WidgetSpec] = Field(max_length=50)
    filters: LayoutFilters | None = None   # version 2 only


# This is an allowlist of data capabilities already exposed by Core. Each
# capability maps to its existing permission and relevant data scope.
WIDGETS: dict[str, dict[str, Any]] = {
    "overview": {"title": "Overview", "permission": "dashboard.view", "systems": None},
    "trends": {"title": "Trends", "permission": "dashboard.view", "systems": None},
    "equipment_health": {"title": "Equipment health", "permission": "equipment.view", "systems": None},
    "alerts": {"title": "Alerts", "permission": "alerts.view", "systems": None},
    "incidents": {"title": "Incidents", "permission": "incidents.view", "systems": None},
    "freshness": {"title": "Data freshness", "permission": "sources.view", "systems": None},
    "source_liveness": {"title": "Source liveness", "permission": "sources.view", "systems": None},
    "data_gaps": {"title": "Data gaps", "permission": "sources.view", "systems": None},
    "chat": {"title": "Assistant", "permission": "chat.use", "systems": ANALYTICS_SYSTEMS},
    "analytics": {"title": "Analytics", "permission": "analytics.run", "systems": ANALYTICS_SYSTEMS},
}
SYSTEM_ALIASES = {"NETWORK": "NETWORKING", "ACCESS": "ACCESS_CONTROL"}
ALLOWED_CONFIG = {"building_code", "system_type", "hours"}
V2_ONLY_CONFIG = {"title"}                 # custom widget title (version 2 layouts only)
# One instance at most: Overview drives the health band and Assistant is a single conversation surface (decision D5).
SINGLE_INSTANCE = frozenset({"overview", "chat"})
WIDGET_HOURS = {6, 12, 24, 48, 168}
FILTER_HOURS = {1, 6, 12, 24, 48, 72, 168}   # the same choices as the dashboard filter bar
TITLE_MAX = 80


def _authz(request: Request) -> Authorization:
    authz = getattr(request.state, "authorization", None)
    if not isinstance(authz, Authorization):
        raise HTTPException(403, "A user account is required for dashboard layouts.")
    return authz


def _scope_pairs(cur, authz: Authorization) -> list[dict[str, Any]]:
    cur.execute("SELECT building_id, building_code FROM buildings")
    building_codes = {row["building_id"]: row["building_code"] for row in cur.fetchall()}
    pairs = []
    for scope in authz.scopes:
        pairs.append({
            "building_id": scope.building_id,
            "building_code": building_codes.get(scope.building_id) if scope.building_id is not None else None,
            "system_type": scope.system_type_code,
        })
    return pairs


def _widget_available(widget_id: str, authz: Authorization) -> bool:
    widget = WIDGETS.get(widget_id)
    if widget:
        authz = authz.for_permissions([widget["permission"]])
    if not widget or not authz.allows(widget["permission"]) or not authz.scopes:
        return False
    systems = widget["systems"]
    return systems is None or any(scope.system_type_code is None or scope.system_type_code in systems
                                  for scope in authz.scopes)


def _available_widgets(cur, authz: Authorization) -> list[dict[str, Any]]:
    return [
        {"widget_id": widget_id, "title": spec["title"], "required_permission": spec["permission"],
         "scopes": [scope for scope in _scope_pairs(cur, authz.for_permissions([spec["permission"]]))
                    if spec["systems"] is None or scope["system_type"] is None
                    or scope["system_type"] in spec["systems"]]}
        for widget_id, spec in WIDGETS.items()
        if _widget_available(widget_id, authz)
    ]


def _layout_dict(layout: DashboardLayout) -> dict[str, Any]:
    return layout.model_dump(mode="json", exclude_none=True)


def _clean_title(raw: Any) -> str:
    if not isinstance(raw, str):
        raise HTTPException(422, "Widget title must be text.")
    title = raw.strip()
    if not 1 <= len(title) <= TITLE_MAX or any(ord(c) < 32 or ord(c) == 127 for c in title):
        raise HTTPException(422, f"Widget title must be 1 to {TITLE_MAX} characters on one line.")
    return title


def _canonical_system(cur, raw: Any) -> str:
    if not isinstance(raw, str):
        raise HTTPException(422, "system_type must be a string.")
    system = SYSTEM_ALIASES.get(raw.upper(), raw.upper())
    cur.execute("SELECT code FROM system_types WHERE code=%s", (system,))
    if cur.fetchone() is None:
        raise HTTPException(422, "Unknown system_type in widget settings.")
    return system


def _validate_filters(cur, filters: LayoutFilters, authz: Authorization) -> None:
    """A dashboard's saved filters: known values, and a building/system the saver may see. Canonicalizes system_type."""
    if filters.hours is not None and filters.hours not in FILTER_HOURS:
        raise HTTPException(422, "Dashboard hours must be one of 1, 6, 12, 24, 48, 72, or 168.")
    system = _canonical_system(cur, filters.system_type) if filters.system_type is not None else None
    building_id = None
    if filters.building_code is not None:
        cur.execute("SELECT building_id FROM buildings WHERE building_code=%s", (filters.building_code,))
        row = cur.fetchone()
        if row is None:
            raise HTTPException(422, "Unknown building_code in dashboard filters.")
        building_id = row["building_id"]
    # A filter only narrows what widgets show (the data endpoints enforce scope again), so it is enough that some scope of
    # the saver overlaps it: a building-only filter is fine for someone scoped to one system in that building.
    if (system is not None or building_id is not None) and not any(
            (building_id is None or sc.building_id is None or sc.building_id == building_id)
            and (system is None or sc.system_type_code is None or sc.system_type_code == system)
            for sc in authz.scopes):
        raise HTTPException(403, "Dashboard filters exceed the assigned building or system scope.")
    filters.system_type = system


def _validate_layout(cur, payload: DashboardLayout, authz: Authorization, *, role_default: bool = False) -> dict[str, Any]:
    v2 = payload.version == 2
    if role_default and v2:
        raise HTTPException(422, "Role default layouts use version 1.")
    if not v2 and payload.filters is not None:
        raise HTTPException(422, "Dashboard filters need a version 2 layout.")
    allowed = {item["widget_id"] for item in _available_widgets(cur, authz)}
    seen: set[str] = set()
    instances: set[str] = set()
    boxes: list[tuple[int, int, int, int]] = []
    for widget in payload.widgets:
        if widget.widget_id not in WIDGETS:
            raise HTTPException(422, f"Unknown dashboard widget: {widget.widget_id}.")
        if widget.widget_id not in allowed:
            raise HTTPException(403, f"Dashboard widget is not permitted: {widget.widget_id}.")
        if v2:
            if widget.instance_id is None or not INSTANCE_ID_RE.match(widget.instance_id):
                raise HTTPException(422, "Every widget needs an instance_id of 1 to 64 letters, digits, '-' or '_'.")
            if widget.instance_id in instances:
                raise HTTPException(422, f"Duplicate widget instance: {widget.instance_id}.")
            instances.add(widget.instance_id)
            if widget.widget_id in SINGLE_INSTANCE and widget.widget_id in seen:
                raise HTTPException(422, f"Widget {widget.widget_id} can appear only once on a dashboard.")
        else:
            if widget.instance_id is not None:
                raise HTTPException(422, "instance_id needs a version 2 layout.")
            if widget.widget_id in seen:
                raise HTTPException(422, f"Duplicate dashboard widget: {widget.widget_id}.")
        seen.add(widget.widget_id)
        if widget.x + widget.w > 12:
            raise HTTPException(422, "Widget exceeds the 12-column dashboard grid.")
        for key in widget.config:
            if key not in ALLOWED_CONFIG and not (v2 and key in V2_ONLY_CONFIG):
                raise HTTPException(422, f"Unsupported widget setting: {key}.")
        if "title" in widget.config:
            widget.config["title"] = _clean_title(widget.config["title"])
        hours = widget.config.get("hours")
        if hours is not None and (isinstance(hours, bool) or not isinstance(hours, int)
                                  or hours not in WIDGET_HOURS):
            raise HTTPException(422, "Widget hours must be one of 6, 12, 24, 48, or 168.")
        building_code = widget.config.get("building_code")
        system = widget.config.get("system_type")
        if system is not None:
            if not isinstance(system, str):
                raise HTTPException(422, "system_type must be a string.")
            system = SYSTEM_ALIASES.get(system.upper(), system.upper())
            cur.execute("SELECT code FROM system_types WHERE code=%s", (system,))
            if cur.fetchone() is None:
                raise HTTPException(422, "Unknown system_type in widget settings.")
            supported_systems = WIDGETS[widget.widget_id]["systems"]
            if supported_systems is not None and system not in supported_systems:
                raise HTTPException(422, f"Widget {widget.widget_id} does not support system_type {system}.")
        building_id = None
        if building_code is not None:
            if not isinstance(building_code, str):
                raise HTTPException(422, "building_code must be a string.")
            cur.execute("SELECT building_id FROM buildings WHERE building_code=%s", (building_code,))
            row = cur.fetchone()
            if row is None:
                raise HTTPException(422, "Unknown building_code in widget settings.")
            building_id = row["building_id"]
        if building_code is not None or system is not None:
            widget_authz = authz.for_permissions([WIDGETS[widget.widget_id]["permission"]])
            if not widget_authz.allows_scope(building_id, system):
                raise HTTPException(403, "Widget settings exceed the assigned building or system scope.")
        # Canonicalize aliases before persistence.
        if system is not None:
            widget.config["system_type"] = system
        box = (widget.x, widget.y, widget.x + widget.w, widget.y + widget.h)
        if any(box[0] < other[2] and box[2] > other[0] and
               box[1] < other[3] and box[3] > other[1] for other in boxes):
            raise HTTPException(422, "Dashboard widgets may not overlap.")
        boxes.append(box)
    if v2:
        payload.filters = payload.filters or LayoutFilters()
        _validate_filters(cur, payload.filters, authz)
    return _layout_dict(payload)


def _widget_scope_allowed(cur, widget: WidgetSpec, authz: Authorization) -> bool:
    building_code = widget.config.get("building_code")
    system = widget.config.get("system_type")
    if building_code is None and system is None:
        return True
    building_id = None
    if building_code is not None:
        cur.execute("SELECT building_id FROM buildings WHERE building_code=%s", (building_code,))
        row = cur.fetchone()
        if row is None:
            return False
        building_id = row["building_id"]
    if system is not None:
        if not isinstance(system, str):
            return False
        system = SYSTEM_ALIASES.get(system.upper(), system.upper())
    spec = WIDGETS.get(widget.widget_id)
    if spec is not None:
        authz = authz.for_permissions([spec["permission"]])
    return authz.allows_scope(building_id, system)


def _user_role_ids(cur, user_id: int) -> list[int]:
    cur.execute("SELECT role_id FROM user_roles WHERE user_id=%s ORDER BY role_id", (user_id,))
    return [row["role_id"] for row in cur.fetchall()]


def _role_authorization(cur, role_id: int) -> Authorization:
    cur.execute("SELECT role_id FROM roles WHERE role_id=%s", (role_id,))
    if cur.fetchone() is None:
        raise HTTPException(404, "Role not found.")
    cur.execute("SELECT permission_code FROM role_permissions WHERE role_id=%s", (role_id,))
    permissions = frozenset(row["permission_code"] for row in cur.fetchall())
    cur.execute("SELECT building_id, system_type_code FROM role_scopes WHERE role_id=%s", (role_id,))
    scopes = tuple(Scope(row["building_id"], row["system_type_code"]) for row in cur.fetchall())
    return Authorization(user_id=0, email="", permissions=permissions, scopes=scopes)


def _actor_covers_role(actor: Authorization, target: Authorization) -> bool:
    return all(any((owned.building_id is None or owned.building_id == wanted.building_id)
                   and (owned.system_type_code is None or owned.system_type_code == wanted.system_type_code)
                   for owned in actor.scopes) for wanted in target.scopes)


def _default_layout(cur, authz: Authorization, role_ids: list[int]) -> dict[str, Any]:
    widgets: list[dict[str, Any]] = []
    any_saved = False
    selected_theme = "system"
    for role_id in role_ids:
        cur.execute("SELECT layout_json FROM dashboard_layouts WHERE role_id=%s", (role_id,))
        row = cur.fetchone()
        if row:
            if not any_saved:
                selected_theme = row["layout_json"].get("theme", "system")
            any_saved = True
            raw = row["layout_json"]
            try:
                role_layout = DashboardLayout.model_validate(raw)
            except Exception:
                continue
            for item in role_layout.widgets:
                if (item.widget_id not in {w["widget_id"] for w in widgets}
                        and _widget_available(item.widget_id, authz)
                        and _widget_scope_allowed(cur, item, authz)):
                    widgets.append(item.model_dump(mode="json", exclude_none=True))
    if not any_saved:
        available = _available_widgets(cur, authz)
        widgets = [{"widget_id": item["widget_id"], "x": (idx % 2) * 6, "y": (idx // 2) * 4,
                    "w": 6, "h": 4, "config": {}}
                   for idx, item in enumerate(available)]
    else:
        # Role defaults merge by stable widget order; reflow to non-overlapping rows.
        for idx, widget in enumerate(widgets):
            widget["x"] = (idx % 2) * 6
            widget["y"] = (idx // 2) * 4
            widget["w"] = 6
            widget["h"] = 4
            widget.setdefault("config", {})
    return {"version": 1, "theme": selected_theme, "widgets": widgets}


def _visibility(cur, authz: Authorization, raw: Any) -> tuple[dict[str, Any], int, bool]:
    """A stored layout as this caller may see it, how many stored widgets are hidden from them, and whether a saved filter is.
    Permission and scope changes take effect immediately, including on old saved layouts: a widget the caller may no longer
    use, or whose building/system is outside their scope, is dropped. Always the VIEWING caller's rights, never the owner's."""
    layout = DashboardLayout.model_validate(raw)
    stored = len(layout.widgets)
    allowed = {w["widget_id"] for w in _available_widgets(cur, authz)}
    layout.widgets = [w for w in layout.widgets
                      if w.widget_id in allowed and _widget_scope_allowed(cur, w, authz)]
    out = _as_v2(_layout_dict(layout))
    stored_filters = out["filters"]
    out["filters"] = _visible_filters(cur, authz, stored_filters)
    return out, stored - len(layout.widgets), out["filters"] != stored_filters


def _visible_layout(cur, authz: Authorization, raw: Any) -> dict[str, Any]:
    return _visibility(cur, authz, raw)[0]


def _visible_filters(cur, authz: Authorization, filters: dict[str, Any]) -> dict[str, Any]:
    """Saved dashboard filters the caller may still use; a building or system outside their scope is dropped."""
    out = dict(filters)
    for key in ("building_code", "system_type"):
        if key not in out:
            continue
        probe = LayoutFilters(**{key: out[key]})
        try:
            _validate_filters(cur, probe, authz)
        except HTTPException:
            del out[key]
    return out


def _as_v2(layout: dict[str, Any]) -> dict[str, Any]:
    """The same layout as version 2: instance ids default to the widget type (what a version 1 widget was identified by)."""
    return {**layout, "version": 2, "filters": layout.get("filters") or {},
            "widgets": [{**w, "instance_id": w.get("instance_id") or w["widget_id"]} for w in layout.get("widgets", [])]}


def _needs_v2(raw: Any) -> bool:
    """True when a stored layout holds something a version 1 layout cannot say: repeated types, titles, saved filters, or
    instance ids other than the widget type."""
    if not isinstance(raw, dict) or raw.get("version") != 2:
        return False
    widgets = [w for w in raw.get("widgets", []) if isinstance(w, dict)]
    types = [w.get("widget_id") for w in widgets]
    return (bool(raw.get("filters")) or len(types) != len(set(types))
            or any(isinstance(w.get("config"), dict) and "title" in w["config"] for w in widgets)
            or any(w.get("instance_id") not in (None, w.get("widget_id")) for w in widgets))


def _refuse_lossy_v1_save(payload: DashboardLayout, stored_raw: Any) -> None:
    """A version 1 client replaces the whole layout and cannot express version 2 content: refuse instead of dropping it."""
    if payload.version == 1 and _needs_v2(stored_raw):
        raise HTTPException(409, "This dashboard uses repeated widgets, titles or filters that an older client cannot save. "
                                 "Reload the page to edit it.")


# ---- Multiple dashboards (Phase 1): every dashboard belongs to one owner and has its own independent layout ----------------
MAX_DASHBOARDS = 20                       # per owner (product decision D4: recommended value, adjust here only)
DEFAULT_DASHBOARD_NAME = "My dashboard"   # name of the dashboard created from the legacy single layout
EMPTY_LAYOUT: dict[str, Any] = {"version": 1, "theme": "system", "widgets": []}
def _dashboard_id():
    """Path rule for {dashboard_id}: beyond bigint the driver would fail, so refuse it before any query."""
    return Path(ge=1, le=2**63 - 1)

class DashboardCreate(BaseModel):
    """Blank by default. ``copy_from`` copies one of the caller's own dashboards; ``from_role_default`` starts from the role default."""
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=200)
    copy_from: int | None = Field(default=None, ge=1, le=2**63 - 1)
    from_role_default: bool = False


class DashboardUpdate(BaseModel):
    """Only the fields that are sent change. ``description: null`` clears it; ``name`` cannot be null."""
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=200)


def _clean_name(raw: str) -> str:
    name = raw.strip()
    if not 1 <= len(name) <= 80:
        raise HTTPException(422, "Dashboard name must be 1 to 80 characters.")
    return name


def _clean_description(raw: str | None) -> str | None:
    text = (raw or "").strip()
    return text or None


def _iso(value: Any) -> str:
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _summary(row: dict[str, Any]) -> dict[str, Any]:
    """``access`` is the caller's own (owner, edit or view). ``is_default`` is the caller's own default."""
    return {"dashboard_id": row["dashboard_id"], "name": row["name"], "description": row["description"],
            "is_default": row.get("effective_default", row["is_default"]),
            "created_at": _iso(row["created_at"]), "updated_at": _iso(row["updated_at"]),
            "access": row.get("access", "owner"), "owner_user_id": row["owner_user_id"],
            "owner_name": row["owner_name"], "version": row["version"],
            "shared_with_count": row["shared_with_count"] if row.get("access", "owner") == "owner" else None}


def _require_customize(authz: Authorization) -> None:
    if not authz.allows("dashboard.customize"):
        raise HTTPException(403, "Dashboard customization is not permitted.")


def _require_share(authz: Authorization) -> None:
    if not authz.allows("dashboard.share"):
        raise HTTPException(403, "Sharing dashboards is not permitted.")


def _parse_if_match(raw: str | None) -> int | None:
    if raw is None or not raw.strip():
        return None
    text = raw.strip()
    if text.startswith("W/"):
        text = text[2:]
    text = text.strip('"')
    if not re.fullmatch(r"[0-9]{1,10}", text) or not 1 <= int(text) <= 2**31 - 1:
        raise HTTPException(400, "If-Match must be the dashboard version number.")
    return int(text)


def _conflict(code: str, message: str, current_version: int) -> HTTPException:
    return HTTPException(409, detail={"code": code, "message": message, "current_version": current_version})


def _lock_owner(cur, authz: Authorization) -> None:
    """Serialize this user's dashboard changes (cap, default switch, name checks): a second request waits for the first."""
    cur.execute("SELECT user_id FROM users WHERE user_id=%s FOR UPDATE", (authz.user_id,))
    if cur.fetchone() is None:
        raise HTTPException(403, "A user account is required for dashboards.")


def _own(cur, authz: Authorization, dashboard_id: int, *, lock: bool = False) -> dict[str, Any]:
    """The caller's OWN dashboard. Someone else's, shared or not, is a 403 for people who can open it and a 404 for
    everyone else: existence is never revealed to someone with no access."""
    return sharing.load(cur, authz, dashboard_id, need="owner", lock=lock)[0]


def _name_free(cur, owner_id: int, name: str, except_id: int | None) -> None:
    cur.execute("SELECT 1 FROM dashboards WHERE owner_user_id=%s AND lower(name)=lower(%s) "
                "AND dashboard_id IS DISTINCT FROM %s", (owner_id, name, except_id))
    if cur.fetchone() is not None:
        raise HTTPException(409, "You already have a dashboard with this name.")


def _detail(cur, authz: Authorization, row: dict[str, Any], access: str | None = None) -> dict[str, Any]:
    """One dashboard for the caller: its layout as the caller may see it, with how many widgets are hidden from them."""
    row = dict(row)
    row["effective_default"] = row["dashboard_id"] == sharing.listing(cur, authz)[1]   # the CALLER's default, never the owner's
    row["access"] = access or row.get("access") or sharing.access_for(cur, authz, row["dashboard_id"], row["owner_user_id"])
    layout, hidden, _ = _visibility(cur, authz, row["layout_json"])
    return {"dashboard": _summary(row), "layout": layout, "hidden_widget_count": hidden}


def _reload(cur, authz: Authorization, dashboard_id: int) -> dict[str, Any]:
    row, access = sharing.load(cur, authz, dashboard_id)
    return _detail(cur, authz, row, access)


def _role_default(cur, authz: Authorization) -> dict[str, Any]:
    return _default_layout(cur, authz, _user_role_ids(cur, authz.user_id))


def create_router(db, db_errors=()):
    router = APIRouter(prefix="/api/v1/dashboard", tags=["Dashboard Builder"])

    def db_call(fn):
        conn = None
        try:
            conn = db.connection()
            with conn:
                with conn.cursor() as cur:
                    result = fn(conn, cur)
                return result
        except HTTPException:
            raise
        except db_errors as exc:
            raise HTTPException(503, "Dashboard storage is temporarily unavailable.") from exc
        finally:
            if conn is not None:
                conn.close()

    @router.get("/widgets", response_model=DashboardWidgetsResponse)
    def list_widgets(request: Request, authz: Authorization = Depends(_authz)):
        return db_call(lambda conn, cur: {"widgets": _available_widgets(cur, authz)})

    @router.get("/layout/default", response_model=DashboardDefaultLayoutResponse)
    def get_default(request: Request, authz: Authorization = Depends(_authz)):
        def read(conn, cur):
            return {"layout": _default_layout(cur, authz, _user_role_ids(cur, authz.user_id))}
        return db_call(read)

    @router.get("/layout", response_model=DashboardLayoutResponse)
    def get_layout(request: Request, authz: Authorization = Depends(_authz)):
        # Compatibility route: the caller's DEFAULT dashboard (migration 028 copied the old per-user layout into it).
        def read(conn, cur):
            cur.execute("SELECT layout_json FROM dashboards WHERE owner_user_id=%s AND is_default", (authz.user_id,))
            row = cur.fetchone()
            if not row:
                return {"layout": _role_default(cur, authz), "source": "role_default"}
            return {"layout": _visible_layout(cur, authz, row["layout_json"]), "source": "user"}
        return db_call(read)

    @router.put("/layout", response_model=DashboardLayoutResponse)
    def save_layout(payload: DashboardLayout, request: Request, authz: Authorization = Depends(_authz)):
        if not authz.allows("dashboard.customize"):
            raise HTTPException(403, "Dashboard customization is not permitted.")
        def save(conn, cur):
            _lock_owner(cur, authz)
            layout = _validate_layout(cur, payload, authz)
            cur.execute("SELECT dashboard_id, layout_json FROM dashboards WHERE owner_user_id=%s AND is_default FOR UPDATE",
                        (authz.user_id,))
            current = cur.fetchone()
            if current:
                _refuse_lossy_v1_save(payload, current["layout_json"])
                if sharing.has_grants(cur, current["dashboard_id"]):   # this route has no version check: never blind-overwrite a shared board
                    raise HTTPException(409, "This dashboard is shared. Save it from the Dashboards page, which checks for changes made by others.")
                _, hidden, filters_hidden = _visibility(cur, authz, current["layout_json"])
                if hidden or filters_hidden:   # decision D5: the same protection on the original single-layout route
                    cur.execute(sharing.SELECT_DASHBOARD + " WHERE d.dashboard_id=%s", (current["dashboard_id"],))
                    sharing.reject_hidden_content(conn, cur, authz, request, cur.fetchone(), hidden, filters_hidden, "legacy_layout_save")
            layout = _as_v2(layout)   # user dashboards are always stored as version 2
            if current:   # writes the default dashboard; the caller's other dashboards are never touched
                cur.execute("UPDATE dashboards SET layout_json=%s::jsonb, schema_version=2, version=version+1, updated_at=now() "
                            "WHERE dashboard_id=%s RETURNING layout_json", (json.dumps(layout), current["dashboard_id"]))
            else:         # first customization of someone who still follows the role default
                cur.execute("""INSERT INTO dashboards(owner_user_id, name, is_default, layout_json, schema_version, created_by)
                                VALUES (%s, %s, true, %s::jsonb, 2, %s) RETURNING layout_json""",
                            (authz.user_id, DEFAULT_DASHBOARD_NAME, json.dumps(layout), authz.user_id))
            return {"layout": cur.fetchone()["layout_json"], "source": "user"}
        return db_call(save)

    @router.post("/layout/restore-default", response_model=DashboardLayoutResponse)
    def restore_default(request: Request, authz: Authorization = Depends(_authz)):
        if not authz.allows("dashboard.customize"):
            raise HTTPException(403, "Dashboard customization is not permitted.")
        def restore(conn, cur):
            # Legacy meaning: "drop my customization, follow the role default again". With one dashboard that is exactly
            # that (it is removed). With several, no named dashboard is destroyed through this old route: the default
            # one is reset to the role default's content instead (the new UI uses POST /dashboards/{id}/reset).
            _lock_owner(cur, authz)
            cur.execute("SELECT dashboard_id FROM dashboards WHERE owner_user_id=%s ORDER BY is_default DESC LIMIT 2",
                        (authz.user_id,))
            rows = cur.fetchall()
            layout = _role_default(cur, authz)
            shared = False
            if len(rows) == 1:
                cur.execute("SELECT 1 FROM dashboard_grants WHERE dashboard_id=%s LIMIT 1", (rows[0]["dashboard_id"],))
                shared = cur.fetchone() is not None
            if len(rows) == 1 and not shared:   # a shared dashboard is never deleted through this old route (recipients would lose it silently)
                cur.execute("DELETE FROM dashboards WHERE dashboard_id=%s", (rows[0]["dashboard_id"],))
            elif rows:
                cur.execute(sharing.SELECT_DASHBOARD + " WHERE d.dashboard_id=%s", (rows[0]["dashboard_id"],))
                sharing.audit_reset_if_shared(cur, authz, request, cur.fetchone(), _as_v2(layout))
                cur.execute("UPDATE dashboards SET layout_json=%s::jsonb, schema_version=2, version=version+1, updated_at=now() "
                            "WHERE owner_user_id=%s AND is_default", (json.dumps(_as_v2(layout)), authz.user_id))
            return {"layout": layout, "source": "role_default"}
        return db_call(restore)

    @router.put("/layout/default/{role_id}")
    def save_role_default(role_id: int, payload: DashboardLayout, request: Request,
                          authz: Authorization = Depends(_authz)):
        if not authz.allows("roles.manage"):
            raise HTTPException(403, "Role management is not permitted.")
        def save(conn, cur):
            target = _role_authorization(cur, role_id)
            if not _actor_covers_role(authz, target):
                raise HTTPException(403, "You cannot configure a default for scopes outside your own.")
            layout = _validate_layout(cur, payload, target, role_default=True)
            cur.execute("""INSERT INTO dashboard_layouts(role_id, layout_json, created_by)
                            VALUES (%s, %s::jsonb, %s)
                            ON CONFLICT (role_id) WHERE role_id IS NOT NULL
                            DO UPDATE SET layout_json=EXCLUDED.layout_json, updated_at=now()
                            RETURNING layout_json""", (role_id, json.dumps(layout), authz.user_id))
            return {"role_id": role_id, "layout": cur.fetchone()["layout_json"]}
        return db_call(save)

    # ---- Dashboards: the caller's own and the ones shared with them ----------------------------------------------------
    @router.get("/dashboards", response_model=DashboardListResponse)
    def list_dashboards(request: Request, authz: Authorization = Depends(_authz)):
        def read(conn, cur):
            rows, default_id = sharing.listing(cur, authz)
            return {"dashboards": [_summary(r) for r in rows], "default_dashboard_id": default_id,
                    "max_dashboards": MAX_DASHBOARDS}
        return db_call(read)

    @router.get("/dashboards/share-targets", response_model=DashboardShareTargetsResponse)
    def share_targets(request: Request, q: str | None = Query(default=None, max_length=80),
                      authz: Authorization = Depends(_authz)):
        _require_share(authz)
        if q is not None and any(ord(c) < 32 for c in q):
            raise HTTPException(422, "The search text contains invalid characters.")
        sharing.throttle_search(authz.user_id)
        return db_call(lambda conn, cur: sharing.share_targets(cur, authz, q))

    @router.post("/dashboards", status_code=201, response_model=DashboardDetailResponse)
    def create_dashboard(payload: DashboardCreate, request: Request, authz: Authorization = Depends(_authz)):
        _require_customize(authz)
        name, description = _clean_name(payload.name), _clean_description(payload.description)
        if payload.copy_from is not None and payload.from_role_default:
            raise HTTPException(422, "Choose either copy_from or from_role_default, not both.")
        def create(conn, cur):
            _lock_owner(cur, authz)
            cur.execute("SELECT count(*) AS n FROM dashboards WHERE owner_user_id=%s", (authz.user_id,))
            existing = cur.fetchone()["n"]   # only dashboards the caller OWNS count; shared ones never do (decision D9)
            if existing >= MAX_DASHBOARDS:
                raise HTTPException(409, f"You can have at most {MAX_DASHBOARDS} dashboards.")
            _name_free(cur, authz.user_id, name, None)
            if payload.copy_from is not None:
                # A copy of anything the caller can open (own or shared) becomes the caller's own personal dashboard. It is
                # re-validated for the caller, so it can never carry more access than they have; hidden widgets are not copied.
                source, _ = sharing.load(cur, authz, payload.copy_from)
                layout = _validate_layout(cur, DashboardLayout.model_validate(_visible_layout(cur, authz, source["layout_json"])), authz)
            elif payload.from_role_default:
                layout = _role_default(cur, authz)
            else:
                layout = dict(EMPTY_LAYOUT)
            cur.execute("""INSERT INTO dashboards(owner_user_id, name, description, is_default, layout_json, schema_version, created_by)
                             VALUES (%s, %s, %s, %s, %s::jsonb, 2, %s) RETURNING dashboard_id""",
                        (authz.user_id, name, description, existing == 0, json.dumps(_as_v2(layout)), authz.user_id))
            return _reload(cur, authz, cur.fetchone()["dashboard_id"])
        return db_call(create)

    @router.get("/dashboards/{dashboard_id}", response_model=DashboardDetailResponse)
    def get_dashboard(request: Request, dashboard_id: int = _dashboard_id(), authz: Authorization = Depends(_authz)):
        return db_call(lambda conn, cur: _reload(cur, authz, dashboard_id))

    @router.patch("/dashboards/{dashboard_id}", response_model=DashboardDetailResponse)
    def update_dashboard(payload: DashboardUpdate, request: Request, dashboard_id: int = _dashboard_id(),
                         authz: Authorization = Depends(_authz)):
        _require_customize(authz)
        sent = payload.model_fields_set
        if not sent:
            raise HTTPException(422, "Send a name or a description to change.")
        if "name" in sent and payload.name is None:
            raise HTTPException(422, "Dashboard name cannot be empty.")
        def update(conn, cur):
            _lock_owner(cur, authz)
            row = sharing.load(cur, authz, dashboard_id, need="owner", lock=True,
                               owner_only_message="Only the owner can rename this dashboard.")[0]
            name = _clean_name(payload.name) if "name" in sent else row["name"]
            description = _clean_description(payload.description) if "description" in sent else row["description"]
            if "name" in sent:
                _name_free(cur, authz.user_id, name, dashboard_id)
            cur.execute("UPDATE dashboards SET name=%s, description=%s, updated_at=now() WHERE dashboard_id=%s",
                        (name, description, dashboard_id))
            return _reload(cur, authz, dashboard_id)
        return db_call(update)

    @router.put("/dashboards/{dashboard_id}/layout", response_model=DashboardDetailResponse)
    def save_dashboard_layout(payload: DashboardLayout, request: Request, dashboard_id: int = _dashboard_id(),
                              if_match: str | None = Header(default=None),
                              authz: Authorization = Depends(_authz)):
        """Owner or editor. ``If-Match: <version>`` (the dashboard's ``version``) makes the save conditional: if someone saved
        first the answer is 409 DASHBOARD_CONFLICT and nothing is written. An editor must send it (428 otherwise)."""
        _require_customize(authz)
        expected = _parse_if_match(if_match)
        def save(conn, cur):
            cur.execute("SELECT owner_user_id FROM dashboards WHERE dashboard_id=%s", (dashboard_id,))
            probe = cur.fetchone()
            if probe and probe["owner_user_id"] == authz.user_id:
                _lock_owner(cur, authz)   # the owner's own changes are serialized, as before
            stored, access = sharing.load(cur, authz, dashboard_id, need="edit", lock=True)
            if expected is None and (access != "owner" or sharing.has_grants(cur, dashboard_id)):
                # editors always, and the owner once anyone else can edit: a blind save could overwrite their changes
                raise HTTPException(428, "Send the dashboard version you opened in the If-Match header.")
            if expected is not None and expected != stored["version"]:
                raise _conflict("DASHBOARD_CONFLICT", "Someone else saved this dashboard after you opened it.", stored["version"])
            layout = _validate_layout(cur, payload, authz)
            _refuse_lossy_v1_save(payload, stored["layout_json"])
            _, hidden, filters_hidden = _visibility(cur, authz, stored["layout_json"])
            if hidden or filters_hidden:   # decision D5, for owners and editors alike: never silently delete what the saver cannot see
                sharing.reject_hidden_content(conn, cur, authz, request, stored, hidden, filters_hidden, "layout_save")
            cur.execute("UPDATE dashboards SET layout_json=%s::jsonb, schema_version=2, version=version+1, updated_at=now() "
                        "WHERE dashboard_id=%s", (json.dumps(_as_v2(layout)), dashboard_id))
            if access != "owner":
                sharing.audit(cur, authz, request, "dashboard.edited_by_editor", dashboard_id,
                              {"dashboard_id": dashboard_id, "dashboard_name": stored["name"],
                               "owner_user_id": stored["owner_user_id"], "version_before": stored["version"],
                               "widgets": len(layout.get("widgets", []))})
            return _reload(cur, authz, dashboard_id)
        return db_call(save)

    @router.post("/dashboards/{dashboard_id}/default", response_model=DashboardDetailResponse)
    def set_default_dashboard(request: Request, dashboard_id: int = _dashboard_id(), authz: Authorization = Depends(_authz)):
        """Sets the CALLER's default. Own dashboard: as before (and any preference for a shared one is cleared). Shared
        dashboard: stored as the caller's own preference only, so it never changes anyone else's default (decision D8).
        Choosing a default is not customizing, so a person without dashboard.customize may pick a shared one."""
        def make_default(conn, cur):
            _lock_owner(cur, authz)
            row, access = sharing.load(cur, authz, dashboard_id)
            if access == "owner":
                row = sharing.load(cur, authz, dashboard_id, lock=True)[0]   # only the owner's own change locks the row
                _require_customize(authz)
                if not row["is_default"]:   # one statement at a time: the partial unique index allows a single default per owner
                    cur.execute("UPDATE dashboards SET is_default=false WHERE owner_user_id=%s AND is_default", (authz.user_id,))
                    cur.execute("UPDATE dashboards SET is_default=true WHERE dashboard_id=%s", (dashboard_id,))
                cur.execute("DELETE FROM dashboard_user_prefs WHERE user_id=%s", (authz.user_id,))
            else:
                cur.execute("""INSERT INTO dashboard_user_prefs(user_id, default_dashboard_id) VALUES (%s,%s)
                               ON CONFLICT (user_id) DO UPDATE SET default_dashboard_id=EXCLUDED.default_dashboard_id,
                                                                    updated_at=now()""", (authz.user_id, dashboard_id))
            rows, _ = sharing.listing(cur, authz)
            mine = next(r for r in rows if r["dashboard_id"] == dashboard_id)
            return {"dashboard": _summary(mine), "layout": _visible_layout(cur, authz, mine["layout_json"]),
                    "hidden_widget_count": _visibility(cur, authz, mine["layout_json"])[1]}
        return db_call(make_default)

    @router.post("/dashboards/{dashboard_id}/reset", response_model=DashboardDetailResponse)
    def reset_dashboard(request: Request, dashboard_id: int = _dashboard_id(), authz: Authorization = Depends(_authz)):
        _require_customize(authz)
        def reset(conn, cur):
            _lock_owner(cur, authz)
            row = sharing.load(cur, authz, dashboard_id, need="owner", lock=True,
                               owner_only_message="Only the owner can reset this dashboard.")[0]
            fresh = _as_v2(_role_default(cur, authz))
            sharing.audit_reset_if_shared(cur, authz, request, row, fresh)
            cur.execute("UPDATE dashboards SET layout_json=%s::jsonb, schema_version=2, version=version+1, updated_at=now() "
                        "WHERE dashboard_id=%s", (json.dumps(fresh), dashboard_id))
            return _reload(cur, authz, dashboard_id)
        return db_call(reset)

    @router.delete("/dashboards/{dashboard_id}", response_model=DashboardDeleteResponse)
    def delete_dashboard(request: Request, dashboard_id: int = _dashboard_id(), authz: Authorization = Depends(_authz)):
        _require_customize(authz)
        def delete(conn, cur):
            _lock_owner(cur, authz)
            row = sharing.load(cur, authz, dashboard_id, need="owner", lock=True,
                               owner_only_message="Only the owner can delete this dashboard.")[0]
            recipients = sharing.grants_of(cur, dashboard_id)
            cur.execute("DELETE FROM dashboards WHERE dashboard_id=%s", (dashboard_id,))   # grants and preferences cascade
            sharing.audit(cur, authz, request, "dashboard.deleted", dashboard_id,
                          {"dashboard_id": dashboard_id, "dashboard_name": row["name"], "was_default": row["is_default"],
                           "recipients": len(recipients),
                           "recipient_list": [{"type": g["grantee_type"], "id": g["grantee_id"], "name": g["name"],
                                               "access": g["access"]} for g in recipients]})
            cur.execute("SELECT dashboard_id, is_default FROM dashboards WHERE owner_user_id=%s "
                        "ORDER BY is_default DESC, updated_at DESC, dashboard_id DESC LIMIT 1", (authz.user_id,))
            nxt = cur.fetchone()
            if nxt is not None and not nxt["is_default"]:   # the default was deleted: the most recently changed one takes over
                cur.execute("UPDATE dashboards SET is_default=true WHERE dashboard_id=%s", (nxt["dashboard_id"],))
            return {"deleted_dashboard_id": row["dashboard_id"], "default_dashboard_id": sharing.listing(cur, authz)[1]}
        return db_call(delete)

    # ---- Sharing: the owner decides who else may open or edit a dashboard -----------------------------------------------
    @router.get("/dashboards/{dashboard_id}/grants", response_model=DashboardGrantsResponse)
    def get_grants(request: Request, dashboard_id: int = _dashboard_id(), authz: Authorization = Depends(_authz)):
        _require_share(authz)
        def read(conn, cur):
            sharing.load(cur, authz, dashboard_id, need="owner", owner_only_message="Only the owner can see who has access.")
            return {"grants": sharing.grants_of(cur, dashboard_id), "max_grants": sharing.MAX_GRANTS}
        return db_call(read)

    @router.put("/dashboards/{dashboard_id}/grants", response_model=DashboardGrantsResponse)
    def put_grants(payload: sharing.GrantsReplace, request: Request, dashboard_id: int = _dashboard_id(),
                   authz: Authorization = Depends(_authz)):
        _require_share(authz)
        def write(conn, cur):
            row = sharing.load(cur, authz, dashboard_id, need="owner", lock=True,
                               owner_only_message="Only the owner can share this dashboard.")[0]
            return {"grants": sharing.replace_grants(cur, authz, request, row, payload.grants), "max_grants": sharing.MAX_GRANTS}
        return db_call(write)

    return router
