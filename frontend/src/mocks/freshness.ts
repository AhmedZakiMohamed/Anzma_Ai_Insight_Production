// Mock freshness, data gaps and source liveness (VITE_USE_MOCKS=true).
// Fixtures: freshness.json, data_gaps.json, liveness.json are copies of the real samples (3 items each; the real totals were 27).
// URL switch (reload after changing it): ?mock=error | slow | empty | forbidden | many | stale
//   many  -> only DUPLICATES the real rows with a new asset_code suffix (to test paging)
//   stale -> sets snapshot_stale: true (every other mock mode and the default serve snapshot_stale: false)
// Server paging is emulated: limit/offset/total over the fixture. Applied filters: building (code), asset_code (substring,
// case-insensitive), state, status. system_type is NOT applied: the rows carry no system type, and deriving one would be invented.
// state_counts follow the building/asset_code scope but ignore the state filter (assumed, so the chips keep their numbers).
import { ApiError } from '@/api/errors'
import type { RawDataGap, RawDataGaps } from '@/api/models/data_gaps'
import type { RawFreshness, RawFreshnessItem, RawFreshnessState } from '@/api/models/freshness'
import type { RawLiveness } from '@/api/models/liveness'
import type { DataGapFilters, FreshnessFilters, LivenessFilters } from '@/api/normalize'
import dataGapsJson from './data_gaps.json'
import freshnessJson from './freshness.json'
import livenessJson from './liveness.json'

const COPIES = 12
const delay = (ms: number) => new Promise<void>((r) => setTimeout(r, ms))

async function gate(what: string) {
  const mode = new URLSearchParams(window.location.search).get('mock')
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

export async function mockFreshness(f: FreshnessFilters): Promise<RawFreshness> {
  const mode = await gate('freshness')
  const raw = freshnessJson as unknown as RawFreshness
  const all = mode === 'empty' ? [] : mode === 'many' ? duplicate(raw.items) : raw.items
  const scoped = all.filter((r) => inScope(r, f))
  const counts: Record<RawFreshnessState, number> = { FRESH: 0, MISSING: 0, STALE: 0, UNKNOWN: 0 }
  for (const r of scoped) counts[r.freshness] += 1
  const rows: RawFreshnessItem[] = f.state ? scoped.filter((r) => r.freshness === f.state!.toUpperCase()) : scoped
  return { ...raw, snapshot_stale: mode === 'stale', state_counts: counts, ...page(rows, f.limit, f.offset) }
}

export async function mockDataGaps(f: DataGapFilters): Promise<RawDataGaps> {
  const mode = await gate('data gaps')
  const raw = dataGapsJson as unknown as RawDataGaps
  const all = mode === 'empty' ? [] : mode === 'many' ? duplicate(raw.items) : raw.items
  const rows: RawDataGap[] = all.filter((r) => inScope(r, f))
  return { ...raw, status: f.status, ...page(rows, f.limit, f.offset) }
}

/** The real sample has no items; the mock serves exactly that. */
export async function mockLiveness(f: LivenessFilters): Promise<RawLiveness> {
  const mode = await gate('source liveness')
  const raw = livenessJson as unknown as RawLiveness
  return { ...raw, snapshot_stale: mode === 'stale', limit: f.limit, offset: f.offset }
}
