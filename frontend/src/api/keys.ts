// Query key factory. No ad-hoc key arrays elsewhere.
import type { AlertFilters } from './normalize'

export const keys = {
  auth: {
    all: ['auth'] as const,
    me: ['auth', 'me'] as const,
  },
  alerts: {
    all: ['alerts'] as const,
    lists: ['alerts', 'list'] as const,
    list: (filters: AlertFilters) => ['alerts', 'list', filters] as const,
    detail: (id: number) => ['alerts', 'detail', id] as const,
  },
}
