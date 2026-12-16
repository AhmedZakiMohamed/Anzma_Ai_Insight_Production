import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { mockDashboardFilters } from '@/mocks'
import { isMock } from '@/mocks/mode'
import { mockOverview, mockTrends } from '@/mocks/overview'
import type { DashboardFiltersResponse } from '../models/dashboard_filters'
import type { DashboardOverview } from '../models/dashboard_overview'
import type { DashboardTrends } from '../models/dashboard_trends'
import { request } from '../client'
import { keys } from '../keys'
import {
  dashboardFiltersToQuery,
  normalizeDashboardFilters,
  normalizeOverview,
  normalizeTrends,
  type DashboardFilters,
} from '../normalize'

/** Only the three server filters key a query, whatever else a caller's object carries: equal filters share one request. */
const serverFilters = (f: DashboardFilters): DashboardFilters => ({ hours: f.hours, systemType: f.systemType, building: f.building })

/** GET /dashboard/overview: system tiles, KPI cards, incidents by asset. The page header, the widgets and the static fallback all call this hook. */
export function useOverview(filters: DashboardFilters) {
  const mock = isMock('overview')
  const f = serverFilters(filters)
  return useQuery({
    queryKey: keys.dashboard.overview(f, mock),
    queryFn: async () =>
      normalizeOverview(
        mock ? await mockOverview(f) : await request<DashboardOverview>('/dashboard/overview', { query: dashboardFiltersToQuery(f) }),
      ),
    placeholderData: keepPreviousData,
  })
}

/** GET /dashboard/trends: event, temperature, bandwidth and access series plus top assets. */
export function useTrends(filters: DashboardFilters) {
  const mock = isMock('overview')
  const f = serverFilters(filters)
  return useQuery({
    queryKey: keys.dashboard.trends(f, mock),
    queryFn: async () =>
      normalizeTrends(
        mock ? await mockTrends(f) : await request<DashboardTrends>('/dashboard/trends', { query: dashboardFiltersToQuery(f) }),
      ),
    placeholderData: keepPreviousData,
  })
}

/** Options for the global filter bar (system, building). Shared by every dashboard screen. */
export function useDashboardFilters() {
  const mock = isMock('equipment') || isMock('overview')
  return useQuery({
    queryKey: [...keys.dashboard.filters, mock ? 'mock' : 'real'] as const,
    queryFn: async () =>
      normalizeDashboardFilters(
        mock ? await mockDashboardFilters() : await request<DashboardFiltersResponse>('/dashboard/filters'),
      ),
    staleTime: 5 * 60_000,
  })
}
