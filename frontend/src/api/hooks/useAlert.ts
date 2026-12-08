import { useQuery } from '@tanstack/react-query'
import type { RawAlertDetail } from '../models/alert_detail'
import { request } from '../client'
import { keys } from '../keys'
import { normalizeAlertDetail } from '../normalize'
import { USE_MOCKS } from '@/mocks'
import { mockAlertDetail } from '@/mocks/alerts'

export function useAlert(id: number | undefined) {
  return useQuery({
    queryKey: keys.alerts.detail(id ?? -1),
    queryFn: async () => normalizeAlertDetail(USE_MOCKS ? await mockAlertDetail(id!) : await request<RawAlertDetail>(`/alerts/${id}`)),
    enabled: id !== undefined,
  })
}
