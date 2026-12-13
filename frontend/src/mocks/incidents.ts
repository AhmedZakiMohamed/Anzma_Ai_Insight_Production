// DRAFT, not verified against the backend (detail, evidence and status-change parts).
// Mock incidents (VITE_USE_MOCKS=true). Fixtures are copies of real samples: incidents.json (list), alerts.json and
// alert_detail.json (already in this folder). Nothing here invents field values.
//   GET /incidents             real sample shape
//   GET /incidents/{id}        shape from backend code: list item + recommended_actions (no `alerts` array)
//   GET /incidents/{id}/evidence shape from backend code: per-alert evidence; alert_detail.json's evidence if that alert belongs to the incident, else no alerts
//   POST /incidents/{id}/status  DRAFT: returns the updated list item
// URL switch (reload after changing it): ?mock=error | slow | empty | forbidden | many | conflict | readonly
//   many      only DUPLICATES the real rows (new id, title suffix) to test long lists
//   conflict  every status change fails with 409; readonly: every status change fails with 403 (actions disabled)
// Status changes are kept per browser session (sessionStorage), so refresh and Back show the new status.
import { ApiError } from '@/api/errors'
import type { RawAlert, RawAlertDetail } from '@/api/models/alert_detail'
import type { Incident, IncidentsList } from '@/api/models/incidents'
import type { RawIncidentDetail, RawIncidentEvidence, RawIncidentStatusResponse } from '@/api/models/incident_draft'
import type { IncidentFilters, IncidentStatus } from '@/api/normalize'
import alertDetailJson from './alert_detail.json'
import alertsJson from './alerts.json'
import filtersJson from './dashboard_filters.json'
import incidentsJson from './incidents.json'

const COPIES = 10
const STORE_KEY = 'anzma.mock.incidentStatus'
const delay = (ms: number) => new Promise<void>((r) => setTimeout(r, ms))
const mode = () => new URLSearchParams(window.location.search).get('mock')

async function gate() {
  const m = mode()
  await delay(m === 'slow' ? 3000 : 300)
  if (m === 'error') throw new ApiError(500, 'MOCK_ERROR', 'Mock error: the incidents request failed.')
  if (m === 'forbidden') throw new ApiError(403, 'FORBIDDEN', 'Missing permission: incidents.view.')
}

const baseRows = (incidentsJson as unknown as IncidentsList).incidents
const sampledAlerts = (alertsJson as unknown as { items: RawAlert[] }).items
const sampledAlertDetail = alertDetailJson as unknown as RawAlertDetail

function readStore(): Record<string, IncidentStatus> {
  try {
    return JSON.parse(sessionStorage.getItem(STORE_KEY) ?? '{}') as Record<string, IncidentStatus>
  } catch {
    return {}
  }
}
function writeStore(s: Record<string, IncidentStatus>) {
  try {
    sessionStorage.setItem(STORE_KEY, JSON.stringify(s))
  } catch {
    /* storage unavailable: changes last until reload only through the fetched data */
  }
}

/** All rows (duplicated under ?mock=many) with this session's status changes applied. */
function allRows(): Incident[] {
  const store = readStore()
  const rows =
    mode() === 'many'
      ? Array.from({ length: COPIES }, (_, k) =>
          baseRows.map((r) => (k === 0 ? r : { ...r, id: r.id + k * 1000, title: `${r.title} (copy ${k})`, rank: r.rank + k * baseRows.length })),
        ).flat()
      : baseRows
  return rows.map((r) => ({ ...r, status: store[String(r.id)] ?? r.status }) as Incident)
}

/** Mock-only system filter: incidents carry no system, so it is derived from the sampled alerts they contain. */
const systemOf = (r: Incident) =>
  r.alert_ids.map((id) => sampledAlerts.find((a) => a.id === id)?.system_type).filter(Boolean)

export async function mockIncidents(f: IncidentFilters): Promise<IncidentsList> {
  await gate()
  if (mode() === 'empty') return { incidents: [] }
  const buildings = (filtersJson as { buildings: { building_code: string; name: string }[] }).buildings
  const buildingName = f.building ? buildings.find((b) => b.building_code === f.building)?.name : undefined
  return {
    incidents: allRows().filter(
      (r) => (!f.systemType || systemOf(r).includes(f.systemType)) && (!f.building || r.building === buildingName),
    ),
  }
}

function find(id: number): Incident {
  const row = allRows().find((r) => r.id === id)
  if (!row) throw new ApiError(404, 'NOT_FOUND', 'Incident not found.')
  return row
}

export async function mockIncidentDetail(id: number): Promise<RawIncidentDetail> {
  await gate()
  const row = find(id)
  return { ...row, recommended_actions: [] }
}

export async function mockIncidentEvidence(id: number): Promise<RawIncidentEvidence> {
  await gate()
  const row = find(id)
  const a = sampledAlertDetail
  if (!row.alert_ids.includes(a.id) || !a.evidence) return { incident_id: id, alerts: [], total: 0, verified: 0, unverified: [] }
  const events = a.evidence.events.map((e) => ({ ...e, verified: true, problem: null }))
  return {
    incident_id: id,
    alerts: [{ alert_id: a.id, rule_id: a.rule_id, evidence_count: a.evidence.event_count, events, facts: a.evidence.facts }],
    total: events.length, verified: events.length, unverified: [],
  }
}

const NEXT: Record<IncidentStatus, IncidentStatus | undefined> = { open: 'acknowledged', acknowledged: 'resolved', resolved: undefined }

export async function mockSetIncidentStatus(id: number, status: IncidentStatus): Promise<RawIncidentStatusResponse> {
  const m = mode()
  await delay(m === 'slow' ? 3000 : 500)
  if (m === 'forbidden' || m === 'readonly') throw new ApiError(403, 'FORBIDDEN', 'Missing permission: incidents.manage.')
  if (m === 'conflict') throw new ApiError(409, 'CONFLICT', 'Mock conflict: the incident was changed by someone else.')
  const row = find(id)
  if (NEXT[row.status as IncidentStatus] !== status)
    throw new ApiError(409, 'INVALID_TRANSITION', `Cannot change an incident from ${row.status} to ${status}.`)
  writeStore({ ...readStore(), [String(id)]: status })
  return { ...row, status } as RawIncidentStatusResponse
}
