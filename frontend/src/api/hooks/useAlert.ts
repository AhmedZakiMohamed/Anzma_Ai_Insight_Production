import { useQuery } from '@tanstack/react-query'
import type { RawAlertDetail } from '../models/alert_detail'
import { request } from '../client'
import { keys } from '../keys'
import { normalizeAlertDetail } from '../normalize'

export function useAlert(id: number | undefined) {
  return useQuery({
    queryKey: keys.alerts.detail(id ?? -1),
    queryFn: async () => normalizeAlertDetail(await request<RawAlertDetail>(`/alerts/${id}`)),
    enabled: id !== undefined,
  })
}
