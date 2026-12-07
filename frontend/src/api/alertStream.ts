import type { AlertStreamLatest, AlertStreamPage } from './models/alert_stream'
import { request } from './client'

export const fetchLatestAlertId = () => request<AlertStreamLatest>('/api/v1/alerts/stream/latest')

export const fetchAlertsAfter = (afterId: number) =>
  request<AlertStreamPage>('/api/v1/alerts/stream', { query: { after_id: afterId, limit: 200 } })
