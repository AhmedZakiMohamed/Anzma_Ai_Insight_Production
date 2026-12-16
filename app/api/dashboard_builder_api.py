"""Versioned, server-validated dashboard layout and widget APIs."""
from __future__ import annotations

import json
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from app.api.response_models import DashboardDefaultLayoutResponse, DashboardLayoutResponse, DashboardWidgetsResponse
from app.boxes.identity.api import Authorization, Scope

ANALYTICS_SYSTEMS = frozenset({"ACCESS_CONTROL", "NETWORKING", "CCTV"})


class WidgetSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    widget_id: str = Field(min_length=1, max_length=64)
    x: int = Field(ge=0, le=11, strict=True)
    y: int = Field(ge=0, le=1000, strict=True)
    w: int = Field(ge=1, le=12, strict=True)
    h: int = Field(ge=1, le=20, strict=True)
    config: dict[str, Any] = Field(default_factory=dict)


class DashboardLayout(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: Literal[1] = 1
    theme: Literal["system", "light", "dark"] = "system"
    widgets: list[WidgetSpec] = Field(max_length=50)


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
    return layout.model_dump(mode="json")


def _validate_layout(cur, payload: DashboardLayout, authz: Authorization) -> dict[str, Any]:
    allowed = {item["widget_id"] for item in _available_widgets(cur, authz)}
    seen: set[str] = set()
    boxes: list[tuple[int, int, int, int]] = []
    for widget in payload.widgets:
        if widget.widget_id not in WIDGETS:
            raise HTTPException(422, f"Unknown dashboard widget: {widget.widget_id}.")
        if widget.widget_id not in allowed:
            raise HTTPException(403, f"Dashboard widget is not permitted: {widget.widget_id}.")
        if widget.widget_id in seen:
            raise HTTPException(422, f"Duplicate dashboard widget: {widget.widget_id}.")
        seen.add(widget.widget_id)
        if widget.x + widget.w > 12:
            raise HTTPException(422, "Widget exceeds the 12-column dashboard grid.")
        for key in widget.config:
            if key not in ALLOWED_CONFIG:
                raise HTTPException(422, f"Unsupported widget setting: {key}.")
        hours = widget.config.get("hours")
        if hours is not None and (isinstance(hours, bool) or not isinstance(hours, int)
                                  or hours not in {6, 12, 24, 48, 168}):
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
                    widgets.append(item.model_dump(mode="json"))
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
        def read(conn, cur):
            roles = _user_role_ids(cur, authz.user_id)
            cur.execute("SELECT layout_json FROM dashboard_layouts WHERE user_id=%s", (authz.user_id,))
            row = cur.fetchone()
            if not row:
                return {"layout": _default_layout(cur, authz, roles), "source": "role_default"}
            layout = DashboardLayout.model_validate(row["layout_json"])
            allowed = {w["widget_id"] for w in _available_widgets(cur, authz)}
            # Permission/scope changes take effect immediately, including on old saved layouts.
            layout.widgets = [w for w in layout.widgets
                              if w.widget_id in allowed and _widget_scope_allowed(cur, w, authz)]
            return {"layout": _layout_dict(layout), "source": "user"}
        return db_call(read)

    @router.put("/layout", response_model=DashboardLayoutResponse)
    def save_layout(payload: DashboardLayout, request: Request, authz: Authorization = Depends(_authz)):
        if not authz.allows("dashboard.customize"):
            raise HTTPException(403, "Dashboard customization is not permitted.")
        def save(conn, cur):
            layout = _validate_layout(cur, payload, authz)
            cur.execute("""INSERT INTO dashboard_layouts(user_id, layout_json, created_by)
                            VALUES (%s, %s::jsonb, %s)
                            ON CONFLICT (user_id) WHERE user_id IS NOT NULL
                            DO UPDATE SET layout_json=EXCLUDED.layout_json, updated_at=now()
                            RETURNING layout_json""", (authz.user_id, json.dumps(layout), authz.user_id))
            return {"layout": cur.fetchone()["layout_json"], "source": "user"}
        return db_call(save)

    @router.post("/layout/restore-default", response_model=DashboardLayoutResponse)
    def restore_default(request: Request, authz: Authorization = Depends(_authz)):
        if not authz.allows("dashboard.customize"):
            raise HTTPException(403, "Dashboard customization is not permitted.")
        def restore(conn, cur):
            cur.execute("DELETE FROM dashboard_layouts WHERE user_id=%s", (authz.user_id,))
            return {"layout": _default_layout(cur, authz, _user_role_ids(cur, authz.user_id)),
                    "source": "role_default"}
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
            layout = _validate_layout(cur, payload, target)
            cur.execute("""INSERT INTO dashboard_layouts(role_id, layout_json, created_by)
                            VALUES (%s, %s::jsonb, %s)
                            ON CONFLICT (role_id) WHERE role_id IS NOT NULL
                            DO UPDATE SET layout_json=EXCLUDED.layout_json, updated_at=now()
                            RETURNING layout_json""", (role_id, json.dumps(layout), authz.user_id))
            return {"role_id": role_id, "layout": cur.fetchone()["layout_json"]}
        return db_call(save)

    return router
