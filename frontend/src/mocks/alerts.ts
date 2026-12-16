// Mock Alerts REST + live socket (module "alerts"; same keys and types as the real samples p2_alerts / p2_alert).
// Fixtures: alerts.json (3 items; its `count` is not reproducible) and alert_detail.json (id 10 only).
// URL switch (remembered for the session, `?mock=` clears it): ?mock=error | slow | empty | forbidden | many | nulls
// `many` duplicates the sample rows (new ids) to test paging. `nulls` nulls the optional fields, adds an unknown
// severity/status/detection method/system and leaves the evidence blocks empty or null.
import { ApiError } from '@/api/errors'
import type { AlertsList } from '@/api/models/alerts'
import type { RawAlert, RawAlertDetail } from '@/api/models/alert_detail'
import type { AlertFilters } from '@/api/normalize'
import type { ConnectionState } from '@/api/socket'
import { mockVariant } from './mode'
import alertDetailJson from './alert_detail.json'
import alertsJson from './alerts.json'

const latency = () => new Promise<void>((r) => setTimeout(r, mockVariant() === 'slow' ? 3000 : 250))
const COPIES = 10

async function gate() {
  await latency()
  const mode = mockVariant()
  if (mode === 'error') throw new ApiError(500, 'MOCK_ERROR', 'Mock error: the alerts request failed.')
  if (mode === 'forbidden') throw new ApiError(403, 'FORBIDDEN', 'Missing permission: alerts.view.')
  return mode
}

const wire = (x: unknown) => x as RawAlert
/** `nulls`: every third row loses its optional fields, every third gets unknown vocabulary values. */
function nullify(rows: RawAlert[]): RawAlert[] {
  return rows.map((a, k) =>
    k % 3 === 0
      ? wire({ ...a, title: null, incident_id: null, zone: null, summary: null, first_ts: null })
      : k % 3 === 1
        ? wire({ ...a, severity: 'NOTICE', status: 'SNOOZED', detection_method: 'HYBRID', system_type: 'LIGHTING' })
        : a,
  )
}

const base = (alertsJson as unknown as { items: RawAlert[] }).items
const sampledDetail = alertDetailJson as unknown as RawAlertDetail
/** Alerts "raised" by the mock socket this session; newest first. They also appear in list and detail calls. */
const live: RawAlert[] = []
const expanded = () =>
  Array.from({ length: COPIES }, (_, k) => base.map((a) => (k === 0 ? a : { ...a, id: a.id + k * 100 }))).flat()
const all = () => {
  const mode = mockVariant()
  const rows = [...live, ...(mode === 'many' ? expanded() : base)]
  return mode === 'nulls' ? nullify(rows) : rows
}

export async function mockAlerts(f: AlertFilters): Promise<Omit<AlertsList, 'items'> & { items: RawAlert[] }> {
  const mode = await gate()
  if (mode === 'empty') return { count: 0, limit: f.limit, offset: f.offset, items: [] }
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
  const mode = await gate()
  const row = all().find((a) => a.id === id)
  if (mode === 'nulls' && row) {
    // Evidence variants by id: missing block, empty block, partial block with nulls.
    const evidence = [null, { facts: {}, events: [], thresholds: {}, event_count: 0 }, { facts: null, events: null, thresholds: null, event_count: null }][id % 3]
    return { ...row, evidence, explanation: null, explanation_source: null } as unknown as RawAlertDetail
  }
  if (id === sampledDetail.id) return sampledDetail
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
