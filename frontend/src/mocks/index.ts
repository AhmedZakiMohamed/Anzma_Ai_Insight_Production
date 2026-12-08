// Mock-first data (VITE_USE_MOCKS=true): real samples served instead of the backend.
// The system filter is applied here so the UI can be exercised; building and hours do not change the fixtures.
import type { DashboardFilters } from '@/api/normalize'
import type { DashboardFiltersResponse } from '@/api/models/dashboard_filters'
import type { DashboardOverview } from '@/api/models/dashboard_overview'
import type { DashboardTrends } from '@/api/models/dashboard_trends'
import filtersJson from './dashboard_filters.json'
import overviewJson from './dashboard_overview.json'
import trendsJson from './dashboard_trends.json'

/** Dev builds only: a production build can never serve mocks, even if the variable is set. */
export const USE_MOCKS = import.meta.env.DEV && import.meta.env.VITE_USE_MOCKS === 'true'

const latency = () => new Promise<void>((r) => setTimeout(r, 300))

export async function mockOverview(f: DashboardFilters): Promise<DashboardOverview> {
  await latency()
  const raw = overviewJson as unknown as DashboardOverview
  if (!f.systemType) return raw
  return {
    ...raw,
    systems: raw.systems.filter((s) => s.type === f.systemType),
    incident_bars: raw.incident_bars.filter((b) => b.system_type === f.systemType),
  }
}

export async function mockTrends(f: DashboardFilters): Promise<DashboardTrends> {
  await latency()
  const raw = trendsJson as unknown as DashboardTrends
  if (!f.systemType) return raw
  const zeros = raw.buckets.map(() => 0)
  const events = Object.fromEntries(
    Object.entries(raw.events_by_system).map(([k, v]) => [k, k === f.systemType ? v : zeros]),
  ) as unknown as DashboardTrends['events_by_system']
  return { ...raw, events_by_system: events }
}

export async function mockDashboardFilters(): Promise<DashboardFiltersResponse> {
  await latency()
  return filtersJson as unknown as DashboardFiltersResponse
}
