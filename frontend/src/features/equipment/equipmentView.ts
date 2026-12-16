import type { EquipmentItem, HealthStatus } from '@/api/normalize'
import type { EquipmentParams, SortKey } from './useEquipmentParams'

/** Most severe first. */
const RANK: Record<HealthStatus, number> = { critical: 0, warning: 1, unknown: 2, ok: 3 }
const collator = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' })

/** Natural direction when a header is first clicked: numbers and dates start descending. */
export const FIRST_DIR: Record<SortKey, 'asc' | 'desc'> = {
  status: 'asc', name: 'asc', system: 'asc', location: 'asc', activeCriticals: 'desc', events: 'desc', lastSeen: 'desc',
}

/** Missing counts sort below any real count. */
const n = (v: number | null) => v ?? -1

const byStatus = (a: EquipmentItem, b: EquipmentItem) =>
  RANK[a.status] - RANK[b.status] || n(b.activeCriticals) - n(a.activeCriticals) || collator.compare(a.name, b.name)

const COMPARE: Record<SortKey, (a: EquipmentItem, b: EquipmentItem) => number> = {
  status: byStatus,
  name: (a, b) => collator.compare(a.name, b.name),
  system: (a, b) => collator.compare(a.systemType, b.systemType),
  location: (a, b) => collator.compare(a.building, b.building) || n(a.floor) - n(b.floor) || collator.compare(a.zone, b.zone),
  activeCriticals: (a, b) => n(a.activeCriticals) - n(b.activeCriticals),
  events: (a, b) => n(a.events) - n(b.events),
  lastSeen: (a, b) => (a.lastSeen ? Date.parse(a.lastSeen) : 0) - (b.lastSeen ? Date.parse(b.lastSeen) : 0),
}

export function matchesSearch(i: EquipmentItem, q: string) {
  const needle = q.toLowerCase()
  return !needle || [i.name, i.zone, i.reason].some((v) => v.toLowerCase().includes(needle))
}

export function countByStatus(items: EquipmentItem[]) {
  const counts: Record<HealthStatus, number> = { critical: 0, warning: 0, unknown: 0, ok: 0 }
  for (const i of items) counts[i.status]++
  return counts
}

export function sortItems(items: EquipmentItem[], { key, dir }: EquipmentParams['sort']) {
  const sign = dir === 'asc' ? 1 : -1
  // Ties fall back to the default order so the list is stable.
  return [...items].sort((a, b) => sign * COMPARE[key](a, b) || byStatus(a, b))
}
