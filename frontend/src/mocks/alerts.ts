// Mock Alerts REST + live socket (VITE_USE_MOCKS=true). Fixtures are the real samples:
// alerts.json (3 items; its `count` of 27 is not reproducible) and alert_detail.json (id 10 only).
import { ApiError } from '@/api/errors'
import type { AlertsList } from '@/api/models/alerts'
import type { RawAlert, RawAlertDetail } from '@/api/models/alert_detail'
import type { AlertFilters } from '@/api/normalize'
import type { ConnectionState } from '@/api/socket'
import alertDetailJson from './alert_detail.json'
import alertsJson from './alerts.json'

const latency = () => new Promise<void>((r) => setTimeout(r, 250))

const base = (alertsJson as unknown as { items: RawAlert[] }).items
const sampledDetail = alertDetailJson as unknown as RawAlertDetail
/** Alerts "raised" by the mock socket this session; newest first. They also appear in list and detail calls. */
const live: RawAlert[] = []
const all = () => [...live, ...base]

export async function mockAlerts(f: AlertFilters): Promise<Omit<AlertsList, 'items'> & { items: RawAlert[] }> {
  await latency()
  const rows = all().filter(
    (a) =>
      (!f.severity || a.severity === f.severity.toUpperCase()) &&
      (!f.status || a.status === f.status.toUpperCase()) &&
      (!f.systemType || a.system_type === f.systemType),
  )
  return { count: rows.length, limit: f.limit, offset: f.offset, items: rows.slice(f.offset, f.offset + f.limit) }
}

/** Only id 10 has a sampled detail. Others reuse their list row with `evidence: null` and no explanation, both allowed by the contract. */
export async function mockAlertDetail(id: number): Promise<RawAlertDetail> {
  await latency()
  if (id === sampledDetail.id) return sampledDetail
  const row = all().find((a) => a.id === id)
  if (!row) throw new ApiError(404, 'NOT_FOUND', 'Alert not found.')
  return { ...row, evidence: null, explanation: null, explanation_source: null }
}

const FIRST_ALERT_MS = 3_000
const ALERT_EVERY_MS = 12_000
const FIRST_LIVE_ID = 1001

/** Stands in for the Socket.IO connection: goes live, then emits `new_alert` payloads (a single Alert, per the contract). */
export function openMockAlertSocket({ onState, onAlert }: { onState: (s: ConnectionState) => void; onAlert: (a: RawAlert) => void }) {
  onState('connecting')
  const timers: ReturnType<typeof setTimeout>[] = []
  timers.push(setTimeout(() => onState('live'), 400))
  let n = 0
  const raise = () => {
    // Field values come from the sampled alerts; the id, status and timestamps are what a new alert changes.
    const tpl = base[n % base.length]
    const now = new Date().toISOString()
    const a: RawAlert = { ...tpl, id: FIRST_LIVE_ID + n, status: 'OPEN', first_ts: now, last_ts: now, detected_ts: now, incident_id: null }
    n++
    live.unshift(a)
    onAlert(a)
    timers.push(setTimeout(raise, ALERT_EVERY_MS))
  }
  timers.push(setTimeout(raise, FIRST_ALERT_MS))
  return () => timers.forEach(clearTimeout)
}
