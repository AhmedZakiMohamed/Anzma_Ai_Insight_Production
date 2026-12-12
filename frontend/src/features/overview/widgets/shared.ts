import type { DashboardFilters } from '@/api/normalize'

/** Rows a compact table widget asks for. */
export const COMPACT_LIMIT = 8

/** Query string for "View all": the scope the widget used, in the global filter URL keys (system, building, hours). */
export function scopeQuery(f: DashboardFilters, use: { hours: boolean; building: boolean; system: boolean }): string {
  const p = new URLSearchParams()
  if (use.system && f.systemType) p.set('system', f.systemType)
  if (use.building && f.building) p.set('building', f.building)
  if (use.hours && f.hours !== 24) p.set('hours', String(f.hours))
  const s = p.toString()
  return s ? `?${s}` : ''
}
