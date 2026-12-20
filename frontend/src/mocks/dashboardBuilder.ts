// DRAFT, not verified against the backend. Every shape comes from backend CODE (docs/draft-shapes.md, "Dashboard builder"), not from samples.
// State is in memory: a saved layout survives navigation, a page reload resets it. Validation mirrors the server rules.
// URL switch (reload after changing it): ?mock=ok (default) | slow | error | empty | limited | forbidden | invalid | unavailable | unknown
//   slow         3 s latency            error        every request 500 (the static overview takes over)
//   empty        no widgets available   limited      fewer widgets available (layout drops the rest, like the server)
//   forbidden    save and restore 403   invalid      save 422 in Pydantic array shape (x out of range)      unavailable  save and restore 503
//   scoped       pair scopes: MAIN-TOWER + NETWORKING, DATA-CENTER-ANNEX + CCTV (incidents: MAIN-TOWER any system, or CCTV in any building)
//   unknown      the layout contains a widget_id this app does not know ("future_widget")
import { ApiError, parseApiError } from '@/api/errors'
import type { RawCatalogWidget, RawLayout, RawLayoutResponse, RawLayoutWidget, RawWidgetCatalog } from '@/api/models/dashboardBuilder'
import { preferredSize } from '@/features/overview/widgetSizes'
import { scopeAllows } from '@/components/dashboard/scopeRule'
import filtersJson from './dashboard_filters.json'
import { mockVariant } from './mode'

const delay = (ms: number) => new Promise<void>((r) => setTimeout(r, ms))
const mode = () => mockVariant()
const fail = (status: number, message: string): never => { throw new ApiError(status, `HTTP_${status}`, message) }

async function gate(write = false) {
  const m = mode()
  await delay(m === 'slow' ? 3000 : 300)
  if (m === 'error') fail(500, 'Mock error: the dashboard request failed.')
  if (write && m === 'forbidden') fail(403, 'Missing permission: dashboard.customize.')
  if (write && m === 'unavailable') fail(503, 'Dashboard storage is unavailable.')
}

const GRID = 12
const HOURS = [6, 12, 24, 48, 168]
const FILTER_HOURS = [1, 6, 12, 24, 48, 72, 168]
/** Placed at most once (Overview drives the health band, the Assistant is one conversation); same list as the server. */
const SINGLE = ['overview', 'chat']
const INSTANCE_ID = /^[A-Za-z0-9_-]{1,64}$/
const CHAT_SYSTEMS = ['ACCESS_CONTROL', 'NETWORKING', 'CCTV']
const BUILDINGS = filtersJson.buildings
const SYSTEMS = filtersJson.systems.map((s) => s.code)

const ALL_DATA = [{ building_id: null, building_code: null, system_type: null }]
const W = (widget_id: string, title: string, required_permission: string, systemOnly = false): RawCatalogWidget => ({
  widget_id, title, required_permission,
  scopes: systemOnly ? CHAT_SYSTEMS.map((system_type) => ({ building_id: null, building_code: null, system_type })) : ALL_DATA,
})
const FULL: RawCatalogWidget[] = [
  W('overview', 'Overview', 'dashboard.view'),
  W('trends', 'Trends', 'dashboard.view'),
  W('equipment_health', 'Equipment health', 'equipment.view'),
  W('alerts', 'Alerts', 'alerts.view'),
  W('incidents', 'Incidents', 'incidents.view'),
  W('freshness', 'Data freshness', 'sources.view'),
  W('source_liveness', 'Source liveness', 'sources.view'),
  W('data_gaps', 'Data gaps', 'sources.view'),
  W('chat', 'Assistant', 'chat.use', true),
  W('analytics', 'Reports', 'analytics.run', true),
]
const LIMITED_IDS = ['overview', 'trends', 'alerts', 'incidents']
const FUTURE = 'future_widget'

const pair = (building_code: string | null, system_type: string | null) =>
  ({ building_id: BUILDINGS.find((b) => b.building_code === building_code)?.building_id ?? null, building_code, system_type })
/** Scope PAIRS: a building and a system belong together. */
const SCOPED_PAIRS = [pair('MAIN-TOWER', 'NETWORKING'), pair('DATA-CENTER-ANNEX', 'CCTV')]
const SCOPED_INCIDENTS = [pair('MAIN-TOWER', null), pair(null, 'CCTV')]
const scopedCatalog = (): RawCatalogWidget[] => FULL.map((w) =>
  ['overview', 'trends', 'alerts'].includes(w.widget_id) ? w : { ...w, scopes: w.widget_id === 'incidents' ? SCOPED_INCIDENTS : SCOPED_PAIRS })

function available(): RawCatalogWidget[] {
  const m = mode()
  if (m === 'empty') return []
  if (m === 'scoped') return scopedCatalog()
  if (m === 'limited') return FULL.filter((w) => LIMITED_IDS.includes(w.widget_id))
  return FULL
}

/**
 * No saved layout. The real default is every widget in 2 columns at 6x4; here a widget may be taller (preferredSize, see widgetSizes.ts)
 * and each goes into the shorter column so there are no gaps. TODO: read sizes from the backend catalog later.
 */
function roleDefault(): RawLayout {
  const bottom = [0, 0]
  const widgets: RawLayoutWidget[] = available().map((c) => {
    const [w, h] = preferredSize(c.widget_id)
    const col = bottom[0] <= bottom[1] ? 0 : 1
    const placed = { widget_id: c.widget_id, x: col * 6, y: bottom[col], w, h, config: {} }
    bottom[col] += h
    return placed
  })
  return { version: 1, theme: 'system', widgets }
}

let saved: RawLayout | null = null

/** Like the server, GET silently drops widgets the user may no longer use. */
function visible(layout: RawLayout): RawLayout {
  const ids = new Set(available().map((w) => w.widget_id))
  if (mode() === 'unknown') ids.add(FUTURE)
  return { ...layout, widgets: layout.widgets.filter((w) => ids.has(w.widget_id)) }
}

/** A layout as version 2: instance id = widget type for a version 1 widget (what the server does when it reads one). */
const asV2 = (l: RawLayout): RawLayout => ({
  ...l, version: 2, filters: l.filters ?? {},
  widgets: l.widgets.map((w) => ({ ...w, instance_id: w.instance_id ?? w.widget_id })),
})

function current(): RawLayoutResponse {
  let base = saved ?? roleDefault()
  if (mode() === 'unknown' && !base.widgets.some((w) => w.widget_id === FUTURE)) {
    base = { ...base, widgets: [...base.widgets, { widget_id: FUTURE, x: 0, y: Math.max(0, ...base.widgets.map((w) => w.y + w.h)), w: 6, h: 4, config: {} }] }
  }
  return { layout: saved ? asV2(visible(base)) : visible(base), source: saved ? 'user' : 'role_default' }
}

const isInt = (v: unknown, min: number, max: number): v is number => Number.isInteger(v) && (v as number) >= min && (v as number) <= max
const keysOk = (o: object, allowed: string[]) => Object.keys(o).every((k) => allowed.includes(k))

/** Server rules: 12-column grid, x+w <= 12, no overlap, no duplicate widget_id, allowed hours, scope-limited building/system, no extra fields. */
function validate(layout: RawLayout): void {
  if (!layout || typeof layout !== 'object' || !keysOk(layout, ['version', 'theme', 'widgets', 'filters'])) fail(422, 'Dashboard layout has unsupported fields.')
  if (layout.version !== 1 && layout.version !== 2) fail(422, 'Dashboard layout version must be 1 or 2.')
  const v2 = layout.version === 2
  if (!v2 && layout.filters) fail(422, 'Dashboard filters need a version 2 layout.')
  if (layout.filters) {
    const f = layout.filters
    if (!keysOk(f, ['hours', 'building_code', 'system_type'])) fail(422, 'Dashboard filters have unsupported fields.')
    if (f.hours != null && !FILTER_HOURS.includes(f.hours)) fail(422, 'Dashboard hours must be one of 1, 6, 12, 24, 48, 72 or 168.')
    if (f.building_code != null && !BUILDINGS.some((b) => b.building_code === f.building_code)) fail(422, `Building "${f.building_code}" does not exist.`)
    if (f.system_type != null && !SYSTEMS.includes(f.system_type === 'NETWORK' ? 'NETWORKING' : f.system_type === 'ACCESS' ? 'ACCESS_CONTROL' : f.system_type)) fail(422, `System "${f.system_type}" does not exist.`)
  }
  if (!['system', 'light', 'dark'].includes(layout.theme)) fail(422, 'Dashboard theme must be system, light or dark.')
  if (!Array.isArray(layout.widgets) || layout.widgets.length > 50) fail(422, 'A dashboard may hold at most 50 widgets.')
  const catalog = new Map(available().map((w) => [w.widget_id, w]))
  const seen = new Set<string>()
  const instances = new Set<string>()
  for (const w of layout.widgets) {
    if (!keysOk(w, ['widget_id', 'instance_id', 'x', 'y', 'w', 'h', 'config'])) fail(422, 'Dashboard widget has unsupported fields.')
    const known = catalog.get(w.widget_id)
    if (!known && !(mode() === 'unknown' && w.widget_id === FUTURE)) fail(422, `Dashboard widget "${w.widget_id}" is not available.`)
    if (v2) {
      if (!w.instance_id || !INSTANCE_ID.test(w.instance_id)) fail(422, 'Every widget needs an instance_id of 1 to 64 letters, digits, "-" or "_".')
      if (instances.has(w.instance_id)) fail(422, `Duplicate widget instance: ${w.instance_id}.`)
      instances.add(w.instance_id)
      if (SINGLE.includes(w.widget_id) && seen.has(w.widget_id)) fail(422, `Widget ${w.widget_id} can appear only once on a dashboard.`)
    } else {
      if (w.instance_id) fail(422, 'instance_id needs a version 2 layout.')
      if (seen.has(w.widget_id)) fail(422, `Dashboard widget "${w.widget_id}" appears more than once.`)
    }
    seen.add(w.widget_id)
    if (!isInt(w.x, 0, GRID - 1) || !isInt(w.y, 0, 1000) || !isInt(w.w, 1, GRID) || !isInt(w.h, 1, 20)) fail(422, `Dashboard widget "${w.widget_id}" has a position or size outside the grid.`)
    if (w.x + w.w > GRID) fail(422, `Dashboard widget "${w.widget_id}" extends past the 12-column grid.`)
    const c = w.config ?? {}
    if (!keysOk(c, v2 ? ['building_code', 'system_type', 'hours', 'title'] : ['building_code', 'system_type', 'hours'])) fail(422, `Dashboard widget "${w.widget_id}" has unsupported settings.`)
    if (c.title !== undefined && (typeof c.title !== 'string' || !c.title.trim() || c.title.trim().length > 80)) fail(422, 'Widget title must be 1 to 80 characters.')
    if (c.hours !== undefined && !HOURS.includes(c.hours)) fail(422, 'Dashboard widget hours must be one of 6, 12, 24, 48 or 168.')
    if (c.building_code !== undefined && !BUILDINGS.some((b) => b.building_code === c.building_code)) fail(422, `Building "${c.building_code}" does not exist.`)
    const system = c.system_type === 'NETWORK' ? 'NETWORKING' : c.system_type === 'ACCESS' ? 'ACCESS_CONTROL' : c.system_type
    if (system !== undefined && !SYSTEMS.includes(system)) fail(422, `System "${c.system_type}" does not exist.`)
    // Same rule as the server (allows_scope): some scope pair must cover the building and system together.
    if (known && (c.building_code || system) && !scopeAllows(known.scopes.map((s) => ({ buildingCode: s.building_code, systemCode: s.system_type })), c.building_code ?? undefined, system ?? undefined)) {
      fail(422, `Widget "${w.widget_id}" does not allow this building and system.`)
    }
  }
  const ws = layout.widgets
  for (let i = 0; i < ws.length; i++) {
    for (let j = i + 1; j < ws.length; j++) {
      const a = ws[i], b = ws[j]
      if (a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h) fail(422, 'Dashboard widgets may not overlap.')
    }
  }
}

/** Server canonicalizes system aliases to DB codes. */
const canonical = (layout: RawLayout): RawLayout => asV2({
  ...layout,
  widgets: layout.widgets.map((w) => {
    const s = w.config?.system_type
    const system_type = s === 'NETWORK' ? 'NETWORKING' : s === 'ACCESS' ? 'ACCESS_CONTROL' : s
    return { ...w, config: { ...w.config, ...(system_type ? { system_type } : {}) } }
  }),
})

export async function mockWidgetCatalog(): Promise<RawWidgetCatalog> {
  await gate()
  return { widgets: available() }
}

export async function mockLayout(): Promise<RawLayoutResponse> {
  await gate()
  return current()
}

export async function mockSaveLayout(layout: RawLayout): Promise<RawLayoutResponse> {
  await gate(true)
  if (mode() === 'invalid') {
    // Pydantic-style 422 for an out-of-range x, parsed by the real parseApiError so the array handling is exercised.
    const body = { detail: [{ type: 'less_than_equal', loc: ['body', 'widgets', Math.min(2, Math.max(0, layout.widgets.length - 1)), 'x'], msg: 'Input should be less than or equal to 11', input: 14, ctx: { le: 11 } }] }
    throw await parseApiError(new Response(JSON.stringify(body), { status: 422 }))
  }
  validate(layout)
  saved = canonical(layout)
  return { layout: visible(saved), source: 'user' }
}

export async function mockRestoreDefaultLayout(): Promise<RawLayoutResponse> {
  await gate(true)
  saved = null
  return current()
}
