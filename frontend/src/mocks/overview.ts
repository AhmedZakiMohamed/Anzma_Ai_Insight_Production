// Mock Overview data (dashboard/overview and dashboard/trends). Fixtures: dashboard_overview.json, dashboard_trends.json (real shapes).
// URL switch (remembered for the session, `?mock=` clears it). Variants are prefixed so the layout mock stays independent:
//   ?mock=overview-error | overview-slow | overview-empty | overview-forbidden | overview-nulls | overview-single
//   `empty`: no systems, no incidents, flat series, no top assets. `nulls`: null KPI values (HVAC-only and Networking-only KPIs), null series values,
//   null access_denied, one unknown system type. `single`: one time bucket.
// Any other ?mock=<state> (e.g. `error`) leaves the Overview data on the normal fixtures, so `?mock=error` tests the layout fallback.
// The system filter is applied so the filter bar can be exercised; building and hours do not change the fixtures.
import { ApiError } from '@/api/errors'
import type { DashboardOverview } from '@/api/models/dashboard_overview'
import type { DashboardTrends } from '@/api/models/dashboard_trends'
import type { DashboardFilters } from '@/api/normalize'
import { mockVariant } from './mode'
import overviewJson from './dashboard_overview.json'
import trendsJson from './dashboard_trends.json'

const delay = (ms: number) => new Promise<void>((r) => setTimeout(r, ms))
const wire = <T>(x: unknown) => x as T

async function gate(): Promise<string | null> {
  const v = mockVariant()
  const mode = v?.startsWith('overview-') ? v.slice('overview-'.length) : null
  await delay(mode === 'slow' ? 3000 : 300)
  if (mode === 'error') throw new ApiError(500, 'MOCK_ERROR', 'Mock error: the dashboard request failed.')
  if (mode === 'forbidden') throw new ApiError(403, 'FORBIDDEN', 'Missing permission: dashboard.view.')
  return mode
}

export async function mockOverview(f: DashboardFilters): Promise<DashboardOverview> {
  const mode = await gate()
  const raw = overviewJson as unknown as DashboardOverview
  if (mode === 'empty') return { ...raw, systems: [], incident_bars: [] }
  let out: DashboardOverview = raw
  if (f.systemType) {
    out = {
      ...raw,
      systems: raw.systems.filter((s) => s.type === f.systemType),
      incident_bars: raw.incident_bars.filter((b) => b.system_type === f.systemType),
    }
  }
  if (mode === 'nulls') {
    out = {
      ...out,
      systems: [...out.systems, wire<DashboardOverview['systems'][number]>({ type: 'FUTURE_SYSTEM', status: 'MAINTENANCE', assets: 1, ok: 0, warning: 0, critical: 0, no_data: 0, unknown: 1 })],
      kpis: out.kpis.map((k) => (['avg_zone_temp', 'avg_packet_loss', 'heartbeat_compliance'].includes(k.key) ? wire<DashboardOverview['kpis'][number]>({ ...k, value: null, unit: null, sub: null }) : k)),
    }
  }
  return out
}

export async function mockTrends(f: DashboardFilters): Promise<DashboardTrends> {
  const mode = await gate()
  const raw = trendsJson as unknown as DashboardTrends
  const zeros = raw.buckets.map(() => 0)
  if (mode === 'empty') {
    return {
      ...raw,
      events_by_system: Object.fromEntries(Object.keys(raw.events_by_system).map((k) => [k, zeros])) as unknown as DashboardTrends['events_by_system'],
      hvac_avg_temp: raw.buckets.map(() => null),
      bandwidth_avg: raw.buckets.map(() => null),
      bandwidth_peak: raw.buckets.map(() => null),
      access_granted: null,
      access_denied: zeros,
      top_assets: { labels: [], values: [] },
    }
  }
  let out: DashboardTrends = raw
  if (f.systemType) {
    const events = Object.fromEntries(
      Object.entries(raw.events_by_system).map(([k, v]) => [k, k === f.systemType ? v : zeros]),
    ) as unknown as DashboardTrends['events_by_system']
    out = { ...raw, events_by_system: events }
  }
  if (mode === 'nulls') {
    const holes = (v: (number | null)[]) => v.map((x, i) => (i % 4 === 1 ? null : x))
    out = { ...out, hvac_avg_temp: holes(out.hvac_avg_temp), bandwidth_avg: holes(out.bandwidth_avg), bandwidth_peak: holes(out.bandwidth_peak), access_granted: null, access_denied: null }
  }
  if (mode === 'single') {
    const one = <T,>(v: T[]) => v.slice(-1)
    out = {
      ...out,
      buckets: one(out.buckets),
      events_by_system: Object.fromEntries(Object.entries(out.events_by_system).map(([k, v]) => [k, one(v)])) as unknown as DashboardTrends['events_by_system'],
      hvac_avg_temp: one(out.hvac_avg_temp),
      bandwidth_avg: one(out.bandwidth_avg),
      bandwidth_peak: one(out.bandwidth_peak),
      access_granted: out.access_granted ? one(out.access_granted) : null,
      access_denied: out.access_denied ? one(out.access_denied) : null,
    }
  }
  return out
}
