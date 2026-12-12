// DRAFT, not verified against the backend. Code-derived (docs/draft-shapes.md, "Dashboard builder"), no sample exists.
export interface RawWidgetConfig {
  building_code?: string | null
  system_type?: string | null
  hours?: number | null
}

export interface RawLayoutWidget {
  widget_id: string
  x: number
  y: number
  w: number
  h: number
  config?: RawWidgetConfig | null
}

export interface RawLayout {
  version: number
  theme: string
  widgets: RawLayoutWidget[]
}

export interface RawLayoutResponse {
  layout: RawLayout
  /** Absent on GET /layout/default. */
  source?: 'user' | 'role_default'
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
