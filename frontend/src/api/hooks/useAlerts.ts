import { keepPreviousData, useQuery } from '@tanstack/react-query'
import type { AlertsList } from '../models/alerts'
import type { RawAlert } from '../models/alert_detail'
import { request } from '../client'
import { keys } from '../keys'
import { alertFiltersToQuery, normalizeAlert, type AlertFilters, type AlertPage } from '../normalize'

export function useAlerts(filters: AlertFilters) {
  return useQuery({
    queryKey: keys.alerts.list(filters),
    queryFn: async (): Promise<AlertPage> => {
      const res = await request<Omit<AlertsList, 'items'> & { items: RawAlert[] }>('/alerts', {
        query: alertFiltersToQuery(filters),
      })
      return { ...res, items: res.items.map(normalizeAlert) }
    },
    placeholderData: keepPreviousData,
  })
}
