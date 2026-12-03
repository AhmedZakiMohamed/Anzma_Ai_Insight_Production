# Dashboard Builder API

All routes are versioned under `/api/v1/dashboard`. They use the existing authenticated user principal and RBAC policy. Layouts are scoped to the authenticated user; there is no `user_id` request parameter.

## Routes

| Method and path | Purpose | Required permission |
| --- | --- | --- |
| `GET /api/v1/dashboard/widgets` | Return the widget catalogue entries currently usable by the user | Authenticated user; each widget is filtered by its own permission and non-empty data scope |
| `GET /api/v1/dashboard/layout` | Get the user's saved layout, or role defaults if none is saved | Authenticated user |
| `PUT /api/v1/dashboard/layout` | Create/update the authenticated user's layout | `dashboard.customize` |
| `GET /api/v1/dashboard/layout/default` | Get defaults for the user's assigned roles, merged deterministically | Authenticated user |
| `PUT /api/v1/dashboard/layout/default/{role_id}` | Create/update a role default | `roles.manage`; actor must cover the target role's scopes |
| `POST /api/v1/dashboard/layout/restore-default` | Delete the user's custom layout and return role defaults | `dashboard.customize` |

## Layout contract

Request body for either `PUT` route:

```json
{
  "version": 1,
  "theme": "system",
  "widgets": [
    {"widget_id": "overview", "x": 0, "y": 0, "w": 6, "h": 4, "config": {"hours": 24}}
  ]
}
```

The grid is 12 columns; `x` is 0–11, `y` is 0–1000, `w` is 1–12, and `h` is 1–20. Widgets cannot extend past the grid, overlap, or repeat. Supported themes are `system`, `light`, and `dark`. Configuration keys are limited to `building_code`, `system_type`, and `hours`; hours can be 6, 12, 24, 48, or 168. Supplied building/system selections must exist and fit the user's assigned scope.

## Responses and enforcement

`GET /widgets` returns `{ "widgets": [...] }`. Each entry includes `widget_id`, display `title`, `required_permission`, and the authorized `{building_id, building_code, system_type}` scopes. The allowlisted widget IDs are `overview`, `trends`, `equipment_health`, `alerts`, `incidents`, `freshness`, `source_liveness`, `data_gaps`, `chat`, and `analytics`.

Layout reads return `{ "layout": {"version": 1, "theme": ..., "widgets": [...]}, "source": "user"|"role_default" }`; role-default reads return the `layout` object. Restore returns the role-default layout and `source: "role_default"`. When a saved layout contains a widget whose permission or configured scope is no longer allowed, that widget is omitted from the response immediately. Save attempts containing unknown, unauthorized, malformed, out-of-scope, duplicate, or overlapping widgets are rejected with 422 or 403; no untrusted widget is persisted.

## Persistence

Migration `020_dashboard_layouts` adds one table for either a user layout or a role default. Partial unique indexes enforce one row per user and one per role. Existing saved data and migrations are not rewritten. Apply through the official migration runner only after reviewing its target; this implementation was exercised on the disposable database named in the change report, not a production or customer database.
