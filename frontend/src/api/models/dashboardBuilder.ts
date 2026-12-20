// GET shapes (widgets, layout, layout/default) are sample-verified. PUT/POST responses and the `source` value of a saved layout are NOT verified.
export interface RawWidgetConfig {
  building_code?: string | null
  system_type?: string | null
  hours?: number | null
  /** The server accepts any config key; unknown ones are carried through untouched. */
  [key: string]: unknown
}

export interface RawLayoutWidget {
  widget_id: string
  /** Version 2 layouts. Absent on version 1 (role defaults): the widget type was the identity. */
  instance_id?: string | null
  x: number
  y: number
  w: number
  h: number
  config?: RawWidgetConfig | null
}

/** Version 2: a dashboard's own saved filters. */
export interface RawLayoutFilters {
  hours?: number | null
  building_code?: string | null
  system_type?: string | null
}

export interface RawLayout {
  version: number
  theme: string
  widgets: RawLayoutWidget[]
  /** Version 2 only. */
  filters?: RawLayoutFilters | null
}

export interface RawLayoutResponse {
  layout: RawLayout
  /** Absent on GET /layout/default. */
  source?: string
}

export interface RawCatalogScope {
  building_id: number | null
  building_code: string | null
  system_type: string | null
}

export interface RawCatalogWidget {
  widget_id: string
  title: string
  required_permission: string
  scopes: RawCatalogScope[]
}

export interface RawWidgetCatalog {
  widgets: RawCatalogWidget[]
}

// Multiple dashboards (GET/POST/PATCH/PUT/DELETE /api/v1/dashboard/dashboards...). Shapes follow the OpenAPI contract (DashboardSummary etc. in types.ts).
export interface RawDashboardSummary {
  dashboard_id: number
  name: string
  description: string | null
  is_default: boolean
  created_at: string
  updated_at: string
  /** The caller's own access: owner, edit or view (Phase 3 sharing). */
  access?: 'owner' | 'edit' | 'view'
  owner_user_id?: number | null
  owner_name?: string | null
  /** Layout version: sent back as If-Match when saving. */
  version?: number
  /** Only for the owner: how many recipients (people and roles) the dashboard is shared with. */
  shared_with_count?: number | null
}

export interface RawDashboardList {
  dashboards: RawDashboardSummary[]
  default_dashboard_id: number | null
  max_dashboards: number
}

export interface RawDashboardDetail {
  dashboard: RawDashboardSummary
  layout: RawLayout
  /** Stored widgets this viewer may not see (a count only). */
  hidden_widget_count?: number
}

export interface RawDashboardGrant {
  grant_id: number
  grantee_type: 'user' | 'role'
  grantee_id: number
  name: string | null
  email?: string | null
  access: 'view' | 'edit'
  created_at: string
}

export interface RawDashboardGrants {
  grants: RawDashboardGrant[]
  max_grants: number
}

export interface RawShareTargets {
  users: { user_id: number; display_name: string; email: string }[]
  roles: { role_id: number; name: string }[]
}

export interface RawDashboardDelete {
  deleted_dashboard_id: number
  default_dashboard_id: number | null
}
