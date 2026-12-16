import { useQuery } from '@tanstack/react-query'
import type { RawAlertDetail } from '../models/alert_detail'
import { request } from '../client'
import { keys } from '../keys'
import { normalizeAlertDetail } from '../normalize'
import { mockAlertDetail } from '@/mocks/alerts'
import { isMock } from '@/mocks/mode'

/** GET /alerts/{id}. Fetched by id, so a deep link to an alert outside the current page works. */
export function useAlert(id: number | undefined) {
  const mock = isMock('alerts')
  return useQuery({
    queryKey: keys.alerts.detail(id ?? -1, mock),
    queryFn: async () => normalizeAlertDetail(mock ? await mockAlertDetail(id!) : await request<RawAlertDetail>(`/alerts/${id}`)),
    enabled: id !== undefined,
  })
}
