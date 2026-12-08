import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { mockDashboardFilters, mockOverview, mockTrends, USE_MOCKS } from '@/mocks'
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

export function useOverview(filters: DashboardFilters) {
  return useQuery({
    queryKey: keys.dashboard.overview(filters),
    queryFn: async () =>
      normalizeOverview(
        USE_MOCKS
          ? await mockOverview(filters)
          : await request<DashboardOverview>('/dashboard/overview', { query: dashboardFiltersToQuery(filters) }),
      ),
    placeholderData: keepPreviousData,
  })
}

export function useTrends(filters: DashboardFilters) {
  return useQuery({
    queryKey: keys.dashboard.trends(filters),
    queryFn: async () =>
      normalizeTrends(
        USE_MOCKS
          ? await mockTrends(filters)
          : await request<DashboardTrends>('/dashboard/trends', { query: dashboardFiltersToQuery(filters) }),
      ),
    placeholderData: keepPreviousData,
  })
}

/** Options for the global filter bar (system, building). */
export function useDashboardFilters() {
  return useQuery({
    queryKey: keys.dashboard.filters,
    queryFn: async () =>
      normalizeDashboardFilters(
        USE_MOCKS ? await mockDashboardFilters() : await request<DashboardFiltersResponse>('/dashboard/filters'),
      ),
    staleTime: 5 * 60_000,
  })
}
