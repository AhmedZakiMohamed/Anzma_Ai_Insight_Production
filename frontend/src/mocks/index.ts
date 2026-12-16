// Mock data (dev only, per module, see ./mode.ts): real samples served instead of the backend.
// Overview and trends mocks live in ./overview.ts.
import type { DashboardFiltersResponse } from '@/api/models/dashboard_filters'
import filtersJson from './dashboard_filters.json'

const latency = () => new Promise<void>((r) => setTimeout(r, 300))

export async function mockDashboardFilters(): Promise<DashboardFiltersResponse> {
  await latency()
  return filtersJson as unknown as DashboardFiltersResponse
}
