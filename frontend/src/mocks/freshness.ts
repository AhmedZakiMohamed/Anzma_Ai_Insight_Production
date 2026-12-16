// Mock freshness, data gaps and source liveness (dev only, module `freshness`).
// Fixtures: freshness.json, data_gaps.json, liveness.json are copies of the real samples (3 items each; the real totals were 27).
// URL switch (remembered for the session, `?mock=` clears it): ?mock=error | slow | empty | forbidden | many | stale | nulls | items
//   nulls -> nulls the optional fields, adds an unknown freshness state and an unknown gap cause (tests N/A and neutral fallbacks)
//   items -> Liveness only: two SYNTHETIC rows with the schema keys, to test the generic table (the real sample has no items)
//   many  -> only DUPLICATES the real rows with a new asset_code suffix (to test paging)
//   stale -> sets snapshot_stale: true (every other mock mode and the default serve snapshot_stale: false)
// Server paging is emulated: limit/offset/total over the fixture. Applied filters: building (code), asset_code (substring,
// case-insensitive), state, status. system_type is NOT applied: the rows carry no system type, and deriving one would be invented.
// state_counts follow the building/asset_code scope but ignore the state filter (assumed, so the chips keep their numbers).
import { ApiError } from '@/api/errors'
import type { RawDataGap, RawDataGaps } from '@/api/models/data_gaps'
import type { RawFreshness, RawFreshnessItem, RawFreshnessState } from '@/api/models/freshness'
import type { RawLiveness } from '@/api/models/liveness'
import { mockVariant } from './mode'
import type { DataGapFilters, FreshnessFilters, LivenessFilters } from '@/api/normalize'
import dataGapsJson from './data_gaps.json'
import freshnessJson from './freshness.json'
import livenessJson from './liveness.json'

const COPIES = 12
const delay = (ms: number) => new Promise<void>((r) => setTimeout(r, ms))

async function gate(what: string) {
  const mode = mockVariant()
  await delay(mode === 'slow' ? 3000 : 300)
  if (mode === 'error') throw new ApiError(500, 'MOCK_ERROR', `Mock error: the ${what} request failed.`)
  if (mode === 'forbidden') throw new ApiError(403, 'FORBIDDEN', 'Missing permission: sources.view.')
  return mode
}

const duplicate = <T extends { asset_code: string }>(rows: T[]): T[] =>
  Array.from({ length: COPIES }, (_, k) => rows.map((r) => (k === 0 ? r : { ...r, asset_code: `${r.asset_code}-COPY${k}` }))).flat()

const inScope = (r: { building_code: string; asset_code: string }, f: { building?: string; assetCode?: string }) =>
  (!f.building || r.building_code === f.building) &&
  (!f.assetCode || r.asset_code.toLowerCase().includes(f.assetCode.toLowerCase()))

const page = <T>(rows: T[], limit: number, offset: number) => {
  const items = rows.slice(offset, offset + limit)
  return { limit, offset, total: rows.length, next_offset: offset + limit < rows.length ? offset + limit : null, items }
}

const wire = <T>(x: unknown) => x as T
/** Every third row: null timestamps and ages; every other third: an unknown state. */
const nullFreshness = (r: RawFreshnessItem, k: number): RawFreshnessItem =>
  k % 3 === 0
    ? wire({ ...r, last_observed_at: null, age_seconds: null, expected_interval_seconds: null, evaluated_at: null, open_gap: r.open_gap && { ...r.open_gap, cause: null } })
    : k % 3 === 1 ? wire({ ...r, freshness: 'DEGRADED' }) : r
const nullGap = (r: RawDataGap, k: number): RawDataGap =>
  k % 3 === 0
    ? wire({ ...r, cause: null, cause_updated_at: null, last_evaluated_at: null, expected_interval_seconds: null })
    : k % 3 === 1 ? { ...r, cause: 'SENSOR_FAULT' } : r

export async function mockFreshness(f: FreshnessFilters): Promise<RawFreshness> {
  const mode = await gate('freshness')
  const raw = freshnessJson as unknown as RawFreshness
  const all = mode === 'empty' ? [] : mode === 'many' ? duplicate(raw.items) : raw.items
  const scoped = all.filter((r) => inScope(r, f))
  const counts: Record<RawFreshnessState, number> = { FRESH: 0, MISSING: 0, STALE: 0, UNKNOWN: 0 }
  for (const r of scoped) counts[r.freshness] += 1
  const rows: RawFreshnessItem[] = f.state ? scoped.filter((r) => r.freshness === f.state!.toUpperCase()) : scoped
  const shaped = mode === 'nulls' ? rows.map(nullFreshness) : rows
  return { ...raw, snapshot_stale: mode === 'stale', state_counts: counts, ...page(shaped, f.limit, f.offset) }
}

export async function mockDataGaps(f: DataGapFilters): Promise<RawDataGaps> {
  const mode = await gate('data gaps')
  const raw = dataGapsJson as unknown as RawDataGaps
  const all = mode === 'empty' ? [] : mode === 'many' ? duplicate(raw.items) : raw.items
  const rows: RawDataGap[] = all.filter((r) => inScope(r, f))
  const shaped = mode === 'nulls' ? rows.map(nullGap) : rows
  return { ...raw, status: f.status, ...page(shaped, f.limit, f.offset) }
}

/** Synthetic rows (schema keys, invented values) for ?mock=items only. */
const LIVENESS_DEMO = [
  { building_code: 'demo-building', source_code: 'demo-source-1', state: 'LIVE', evaluated_at: '2026-01-01T00:00:00Z', age_seconds: 12, mass_stale: false, last_error: null, connector_status: { phase: 'idle' } },
  { building_code: 'demo-building', source_code: 'demo-source-2', state: 'SOMETHING_NEW', evaluated_at: '2026-01-01T00:00:00Z', age_seconds: null, mass_stale: true, last_error: 'timeout', extra_field: 7 },
]

/** The real sample has no items; the mock serves exactly that unless ?mock=items. */
export async function mockLiveness(f: LivenessFilters): Promise<RawLiveness> {
  const mode = await gate('source liveness')
  const raw = livenessJson as unknown as RawLiveness
  const demo = mode === 'items' ? wire<RawLiveness['items']>(LIVENESS_DEMO.filter((r) => !f.building || r.building_code === f.building)) : []
  const p = page(demo, f.limit, f.offset)
  return { ...raw, snapshot_stale: mode === 'stale', ...p }
}
