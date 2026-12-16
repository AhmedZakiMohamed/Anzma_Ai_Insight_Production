import { keepPreviousData, useQuery } from '@tanstack/react-query'
import type { RawAlert } from '../models/alert_detail'
import { request } from '../client'
import { keys } from '../keys'
import { mockAlerts } from '@/mocks/alerts'
import { isMock } from '@/mocks/mode'
import { alertFiltersToQuery, normalizeAlertPage, type AlertFilters, type AlertPage } from '../normalize'

type RawPage = { count: number; limit: number; offset: number; items: RawAlert[] }

/** GET /alerts. The Alerts page and the Overview alerts widget share this key when their filters are equal. */
export function useAlerts(filters: AlertFilters) {
  const mock = isMock('alerts')
  return useQuery({
    queryKey: keys.alerts.list(filters, mock),
    queryFn: async (): Promise<AlertPage> =>
      normalizeAlertPage(mock ? await mockAlerts(filters) : await request<RawPage>('/alerts', { query: alertFiltersToQuery(filters) })),
    placeholderData: keepPreviousData,
  })
}
