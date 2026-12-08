// Query key factory. No ad-hoc key arrays elsewhere.
import type { AlertFilters, DashboardFilters } from './normalize'

export const keys = {
  auth: {
    all: ['auth'] as const,
    me: ['auth', 'me'] as const,
  },
  dashboard: {
    all: ['dashboard'] as const,
    filters: ['dashboard', 'filters'] as const,
    overview: (f: DashboardFilters) => ['dashboard', 'overview', f] as const,
    trends: (f: DashboardFilters) => ['dashboard', 'trends', f] as const,
  },
  alerts: {
    all: ['alerts'] as const,
    lists: ['alerts', 'list'] as const,
    list: (filters: AlertFilters) => ['alerts', 'list', filters] as const,
    detail: (id: number) => ['alerts', 'detail', id] as const,
  },
}
