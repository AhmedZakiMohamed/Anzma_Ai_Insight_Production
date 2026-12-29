// Single place for backend casing and code differences. Components use these domain values only.

export type Severity = 'critical' | 'warning' | 'info'
export type IncidentStatus = 'open' | 'acknowledged' | 'resolved'
export type SystemType = 'HVAC' | 'NETWORK' | 'ACCESS' | 'CCTV' | 'FIRE_ALARM'

/** Alert severity arrives UPPERCASE. */
export function normalizeSeverity(raw: string): Severity {
  const v = raw.toLowerCase()
  return v === 'critical' || v === 'warning' ? v : 'info'
}

/** Alerts are UPPERCASE, incidents lowercase; both map to lowercase domain values. */
export function normalizeStatus(raw: string): IncidentStatus {
  const v = raw.toLowerCase()
  return v === 'acknowledged' || v === 'resolved' ? v : 'open'
}

/** dashboard/filters returns DB codes; every other endpoint uses UI codes. */
const DB_TO_UI: Record<string, SystemType> = {
  HVAC: 'HVAC',
  NETWORKING: 'NETWORK',
  ACCESS_CONTROL: 'ACCESS',
  CCTV: 'CCTV',
  FIRE_ALARM: 'FIRE_ALARM',
}
const UI_TO_DB: Record<SystemType, string> = {
  HVAC: 'HVAC',
  NETWORK: 'NETWORKING',
  ACCESS: 'ACCESS_CONTROL',
  CCTV: 'CCTV',
  FIRE_ALARM: 'FIRE_ALARM',
}

export const systemFromDb = (code: string): SystemType | undefined => DB_TO_UI[code]
export const systemToDb = (code: SystemType): string => UI_TO_DB[code]

// ---- Alerts: the only place raw UPPERCASE alert values become domain values ----
import type { AlertEvidence, RawAlert, RawAlertDetail } from './models/alert_detail'

/** Alert-side vocabularies add `unknown` for values the UI has no name for (shown with a neutral style). */
export type AlertSeverity = Severity | 'unknown'
export type AlertStatus = IncidentStatus | 'unknown'
export type DetectionMethod = 'threshold' | 'anomaly' | 'unknown'

export interface Alert {
  id: number
  ruleId: string
  detectionMethod: DetectionMethod
  severity: AlertSeverity
  status: AlertStatus
  title: string
  summary: string
  /** null when the server sent no readable timestamp. */
  firstTs: string | null
  lastTs: string | null
  detectedTs: string | null
  incidentId: number | null
  assetId: number
  assetName: string
  zone: string
  /** Raw UI system code; use `systemLabel` to show it (unknown codes are shown as sent). */
  systemType: string
}

export interface AlertDetail extends Alert {
  evidence: AlertEvidence | null
  explanation: string | Record<string, unknown> | null
  explanationSource: string | null
}

export interface AlertFilters {
  severity?: Severity
  status?: IncidentStatus
  systemType?: SystemType
  limit: number
  offset: number
}

export interface AlertPage {
  count: number
  limit: number
  offset: number
  items: Alert[]
}

const text = (v: unknown): string => (typeof v === 'string' ? v : '')
const num = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null)
const isRecord = (v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null && !Array.isArray(v)
const validIso = (v: unknown): string | null => {
  if (typeof v !== 'string' || v === '') return null
  return Number.isNaN(new Date(v).getTime()) ? null : v
}

function alertSeverity(raw: unknown): AlertSeverity {
  const v = text(raw).toLowerCase()
  return v === 'critical' || v === 'warning' || v === 'info' ? v : 'unknown'
}
function alertStatus(raw: unknown): AlertStatus {
  const v = text(raw).toLowerCase()
  return v === 'open' || v === 'acknowledged' || v === 'resolved' ? v : 'unknown'
}
const SYSTEM_CODES: readonly string[] = ['HVAC', 'NETWORK', 'ACCESS', 'CCTV', 'FIRE_ALARM']
/** Display name of an alert's system code; an unknown code is shown as sent, a missing one as N/A. */
export const systemLabel = (code: string): string =>
  SYSTEM_CODES.includes(code) ? t(`system.${code as SystemType}`) : code || t('common.na')

/** Tolerant: nulls, missing keys and unknown values never throw. Ids are the only required fields. */
export function normalizeAlert(r: RawAlert): Alert {
  const method = text(r.detection_method).toLowerCase()
  return {
    id: r.id,
    ruleId: text(r.rule_id),
    detectionMethod: method === 'anomaly' || method === 'threshold' ? method : 'unknown',
    severity: alertSeverity(r.severity),
    status: alertStatus(r.status),
    title: text(r.title) || text(r.rule_id),
    summary: text(r.summary),
    firstTs: validIso(r.first_ts),
    lastTs: validIso(r.last_ts),
    detectedTs: validIso(r.detected_ts),
    incidentId: num(r.incident_id),
    assetId: num(r.asset_id) ?? 0,
    assetName: text(r.asset_name),
    zone: text(r.zone),
    systemType: text(r.system_type),
  }
}

/** Evidence blocks are open objects in the schema: keep what is there, default what is not. */
function cleanEvidence(raw: unknown): AlertEvidence | null {
  if (!isRecord(raw)) return null
  const events = (Array.isArray(raw.events) ? raw.events : []).filter(isRecord).map((e) => ({
    ts: text(e.ts),
    ref: text(e.ref),
    unit: typeof e.unit === 'string' ? e.unit : null,
    value: e.value,
    source: text(e.source),
    details: isRecord(e.details) ? e.details : {},
    event_id: num(e.event_id) ?? 0,
    record_id: num(e.record_id) ?? 0,
    event_type: text(e.event_type),
  }))
  return {
    source: typeof raw.source === 'string' ? raw.source : undefined,
    facts: isRecord(raw.facts) ? raw.facts : {},
    thresholds: (isRecord(raw.thresholds) ? raw.thresholds : {}) as Record<string, number>,
    events,
    event_count: num(raw.event_count) ?? events.length,
  }
}

export function normalizeAlertDetail(r: RawAlertDetail): AlertDetail {
  const ex: unknown = r.explanation
  return {
    ...normalizeAlert(r),
    evidence: cleanEvidence(r.evidence),
    explanation: typeof ex === 'string' || isRecord(ex) ? ex : null,
    explanationSource: typeof r.explanation_source === 'string' ? r.explanation_source : null,
  }
}

/** Domain filters -> backend query (UPPERCASE enums, UI system codes). */
export function alertFiltersToQuery(f: AlertFilters) {
  return {
    severity: f.severity?.toUpperCase(),
    status: f.status?.toUpperCase(),
    system_type: f.systemType,
    limit: f.limit,
    offset: f.offset,
  }
}

/** Page envelope tolerant of a missing list or count. */
export function normalizeAlertPage(r: { count?: unknown; limit?: unknown; offset?: unknown; items?: RawAlert[] | null }): AlertPage {
  const items = (Array.isArray(r.items) ? r.items : []).filter((i) => typeof i?.id === 'number').map(normalizeAlert)
  return { count: num(r.count) ?? items.length, limit: num(r.limit) ?? items.length, offset: num(r.offset) ?? 0, items }
}

// ---- Dashboard: overview, trends, filters ----
import type { DashboardFiltersResponse } from './models/dashboard_filters'
import type { DashboardOverview } from './models/dashboard_overview'
import type { DashboardTrends } from './models/dashboard_trends'

export const SYSTEM_TYPES: SystemType[] = ['HVAC', 'NETWORK', 'ACCESS', 'CCTV', 'FIRE_ALARM']
export type HealthStatus = 'critical' | 'warning' | 'ok' | 'unknown'

export interface DashboardFilters {
  hours: number
  systemType?: SystemType
  /** Building code (assumed; the contract does not say whether `building` is a code or a name). */
  building?: string
}

/** Models type dates as Date but JSON delivers ISO strings; this accepts both. */

export function normalizeHealth(raw: string | null | undefined): HealthStatus {
  const v = typeof raw === 'string' ? raw.trim().toLowerCase() : ''
  return v === 'critical' || v === 'warning' || v === 'ok' ? v : 'unknown'
}

const toSystem = (raw: string): SystemType => systemFromDb(raw) ?? (raw as SystemType)

/** Overview and trends use UI codes; DB codes are accepted too. An unknown code is undefined, never a guess. */
const knownSystem = (raw: unknown): SystemType | undefined =>
  typeof raw === 'string' ? SYSTEM_TYPES.find((s) => s === raw) ?? systemFromDb(raw) : undefined
/** A finite number or the fallback: counts and series values are never trusted to be numbers. */
const count = (v: unknown, fallback = 0): number => (typeof v === 'number' && Number.isFinite(v) ? v : fallback)
const numList = (v: unknown): (number | null)[] => (Array.isArray(v) ? v.map(num) : [])
/** ISO string for a valid date, otherwise undefined. */
const isoOpt = (v: unknown): string | undefined => {
  const d = typeof v === 'string' || v instanceof Date ? new Date(v) : null
  return d && !Number.isNaN(d.getTime()) ? d.toISOString() : undefined
}

export interface SystemHealth {
  type: SystemType
  status: HealthStatus
  assets: number
  ok: number
  warning: number
  critical: number
  noData: number
  unknown: number
}
export interface Kpi {
  key: string
  label: string
  value: number | null
  unit: string
  definition: string
  sub: string | null
}
export interface IncidentBar {
  assetId: number
  assetName: string
  /** null = a system code this app does not know. */
  systemType: SystemType | null
  resolved: number
  warning: number
  critical: number
  info: number
}
export interface Overview {
  /** undefined = the server sent no usable window end. */
  asOf: string | undefined
  hours: number
  systems: SystemHealth[]
  kpis: Kpi[]
  incidentBars: IncidentBar[]
}

export function normalizeOverview(r: DashboardOverview): Overview {
  // Defensive on purpose: the schema allows extra keys and a null here must never throw. Systems this app cannot name are left out.
  return {
    asOf: isoOpt(r.window?.to) ?? isoOpt(r.window?.as_of),
    hours: count(r.window?.hours),
    systems: (r.systems ?? []).flatMap((s) => {
      const type = knownSystem(s.type)
      return type
        ? [{ type, status: normalizeHealth(s.status), assets: count(s.assets), ok: count(s.ok), warning: count(s.warning), critical: count(s.critical), noData: count(s.no_data), unknown: count(s.unknown) }]
        : []
    }),
    // A null value means the metric does not apply to the selected systems (avg_zone_temp: HVAC only, avg_packet_loss: Networking only).
    kpis: (r.kpis ?? []).map((k) => ({
      key: k.key,
      label: k.label,
      value: num(k.value),
      unit: k.unit ?? '',
      definition: k.definition ?? '',
      sub: k.sub ?? null,
    })),
    incidentBars: (r.incident_bars ?? []).map((b) => ({
      assetId: b.asset_id,
      assetName: b.asset_name,
      systemType: knownSystem(b.system_type) ?? null,
      resolved: count(b.resolved),
      warning: count(b.warning),
      critical: count(b.critical),
      info: count(b.info),
    })),
  }
}

export interface Trends {
  asOf: string | undefined
  hours: number
  buckets: string[]
  eventsBySystem: Record<SystemType, number[]>
  hvacAvgTemp: (number | null)[]
  bandwidthAvg: (number | null)[]
  bandwidthPeak: (number | null)[]
  bandwidthUnit: string
  /** null = the caller's scope has no access-control system (the chart is not applicable); [] = no series. */
  accessDenied: number[] | null
  topAssets: { label: string; value: number }[]
}

export function normalizeTrends(r: DashboardTrends): Trends {
  const buckets = (r.buckets ?? []).flatMap((b) => isoOpt(b) ?? [])
  const byKey = (r.events_by_system ?? {}) as Record<string, unknown>
  // Missing systems become empty series; unknown keys are ignored. Series are cut or padded to the bucket count so a chart never misaligns.
  const fit = (v: (number | null)[]) => buckets.map((_, i) => v[i] ?? null)
  const events = Object.fromEntries(
    SYSTEM_TYPES.map((s) => [s, Array.isArray(byKey[s]) ? buckets.map((_, i) => count((byKey[s] as unknown[])[i])) : []]),
  ) as Record<SystemType, number[]>
  const labels = Array.isArray(r.top_assets?.labels) ? r.top_assets.labels : []
  const values = Array.isArray(r.top_assets?.values) ? r.top_assets.values : []
  return {
    asOf: isoOpt(r.window?.to),
    hours: count(r.window?.hours),
    buckets,
    eventsBySystem: events,
    hvacAvgTemp: fit(numList(r.hvac_avg_temp)),
    bandwidthAvg: fit(numList(r.bandwidth_avg)),
    bandwidthPeak: fit(numList(r.bandwidth_peak)),
    bandwidthUnit: typeof r.bandwidth_unit === 'string' ? r.bandwidth_unit : '',
    accessDenied: Array.isArray(r.access_denied) ? buckets.map((_, i) => count(r.access_denied?.[i])) : null,
    topAssets: labels.map((label, i) => ({ label: String(label), value: count(values[i]) })),
  }
}

export interface FilterOptions {
  systems: { code: SystemType; assets: number | null }[]
  buildings: { id: number; code: string; name: string }[]
}

export function normalizeDashboardFilters(r: DashboardFiltersResponse): FilterOptions {
  return {
    // Unknown system codes cannot be sent back as a filter, so they are left out.
    systems: (r.systems ?? []).flatMap((s) => {
      const code = systemFromDb(s.code)
      return code ? [{ code, assets: s.assets ?? null }] : []
    }),
    buildings: (r.buildings ?? []).map((b) => ({ id: b.building_id, code: b.building_code, name: b.name })),
  }
}

export function dashboardFiltersToQuery(f: DashboardFilters) {
  return { hours: f.hours, system_type: f.systemType, building: f.building }
}

// ---- Equipment health: dashboard/equipment-health ----
import type { EquipmentHealth as RawEquipmentHealth } from './models/dashboard_equipment-health'

export interface EquipmentItem {
  assetId: number
  name: string
  systemType: SystemType
  building: string
  /** null = the server sent no floor. */
  floor: number | null
  zone: string
  status: HealthStatus
  /** Plain text of a status we do not know (only when `status` is 'unknown'), else ''. */
  statusText: string
  reason: string
  /** Counts: null = not reported (shown as N/A, never 0). */
  events: number | null
  faults: number | null
  warnings: number | null
  criticals: number | null
  activeCriticals: number | null
  /** null = the service has never seen this asset. */
  lastSeen: string | null
}

export interface EquipmentHealthData {
  /** undefined when the window end is missing or unreadable. */
  asOf: string | undefined
  hours: number
  items: EquipmentItem[]
}

const toNum = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null)
const toText = (v: unknown): string => (typeof v === 'string' ? v : '')
const safeIso = (v: unknown): string | null => {
  if (typeof v !== 'string' && !(v instanceof Date)) return null
  const d = new Date(v)
  return Number.isNaN(d.getTime()) ? null : d.toISOString()
}
/** "NO_DATA" -> "No data": an unrecognised status shown as plain text (capped so it cannot break the layout). */
const statusText = (raw: unknown) => {
  const s = toText(raw).trim().replace(/[_-]+/g, ' ').slice(0, 24)
  return s ? s.charAt(0).toUpperCase() + s.slice(1).toLowerCase() : ''
}

/** Tolerant: null counts, null or unknown status/system, missing window or items never throw. */
export function normalizeEquipmentHealth(r: RawEquipmentHealth): EquipmentHealthData {
  return {
    asOf: safeIso(r.window?.to) ?? undefined,
    hours: toNum(r.window?.hours) ?? 0,
    items: (r.items ?? []).map((i) => {
      const status = normalizeHealth(i.status)
      return {
        assetId: i.asset_id,
        name: toText(i.name),
        systemType: toSystem(toText(i.system_type)),
        building: toText(i.building),
        floor: toNum(i.floor),
        zone: toText(i.zone),
        status,
        statusText: status === 'unknown' ? statusText(i.status) : '',
        reason: toText(i.reason),
        events: toNum(i.events),
        faults: toNum(i.faults),
        warnings: toNum(i.warnings),
        criticals: toNum(i.criticals),
        activeCriticals: toNum(i.active_criticals),
        lastSeen: safeIso(i.last_seen),
      }
    }),
  }
}

// ---- Incidents: GET /incidents (real sample), detail/evidence/status (shapes from backend code, see docs/draft-shapes.md) ----
import type { Incident as RawIncident } from './models/incidents'
import type { RawIncidentDetail, RawIncidentEvidence } from './models/incident_draft'

/** Next valid transition for each status; `resolved` is final. */
export type IncidentTransition = 'acknowledged' | 'resolved'

export interface Incident {
  id: number
  title: string
  severity: Severity
  status: IncidentStatus
  firstTs: string
  lastTs: string
  groupingRule: string
  locationId: number
  zone: string
  building: string
  alertIds: number[]
  /** API order is already ranked; `rank` is kept but not displayed or used to re-sort. */
  rank: number
}

/** The server returns the alerts of an incident only as ids (`alertIds`); their details are at /alerts?alert=ID. */
export type IncidentDetail = Incident

/** The incidents endpoint takes only system and building (no hours, no paging). */
export interface IncidentFilters {
  systemType?: SystemType
  building?: string
}

const str = (v: unknown): string => (typeof v === 'string' ? v : '')

/** Tolerant: null/missing strings become '', unreadable dates stay '' (shown as N/A), null alert ids are dropped, unknown enums fall back. */
export function normalizeIncident(r: RawIncident): Incident {
  return {
    id: r.id,
    title: str(r.title),
    severity: normalizeSeverity(str(r.severity)),
    status: normalizeStatus(str(r.status)),
    firstTs: isoOpt(r.first_ts) ?? '',
    lastTs: isoOpt(r.last_ts) ?? '',
    groupingRule: str(r.grouping_rule),
    locationId: num(r.location_id) ?? 0,
    zone: str(r.zone),
    building: str(r.building),
    // The list route can return [null] for an incident without alerts; the detail routes drop the null.
    alertIds: (Array.isArray(r.alert_ids) ? r.alert_ids : []).filter((id): id is number => typeof id === 'number'),
    rank: num(r.rank) ?? 0,
  }
}

export function normalizeIncidentDetail(r: RawIncidentDetail): IncidentDetail {
  return normalizeIncident(r)
}

/** GET /incidents list: rows without a numeric id are dropped. */
export function normalizeIncidentList(r: { incidents?: RawIncident[] | null }): Incident[] {
  return (Array.isArray(r.incidents) ? r.incidents : []).filter((i) => typeof i?.id === 'number').map(normalizeIncident)
}

export interface IncidentAlertEvidence {
  alertId: number
  ruleId: string
  evidence: AlertEvidence
}
export interface IncidentEvidence {
  alerts: IncidentAlertEvidence[]
  total: number
  verified: number
  unverified: { alertId: number | null; ref: string; problem: string }[]
}

/** GET /incidents/{id}/evidence. Event rows and facts are open objects: kept as received, defaulted when absent. */
export function normalizeIncidentEvidence(r: RawIncidentEvidence): IncidentEvidence {
  const alerts = (Array.isArray(r.alerts) ? r.alerts : []).filter(isRecord).map((a) => {
    const ev = cleanEvidence({ facts: a.facts, events: a.events, event_count: a.evidence_count })
    return { alertId: num(a.alert_id) ?? 0, ruleId: str(a.rule_id), evidence: ev ?? { facts: {}, events: [], thresholds: {}, event_count: 0 } }
  })
  const unverified = (Array.isArray(r.unverified) ? r.unverified : []).filter(isRecord).map((u) => ({
    alertId: num(u.alert_id) ?? null, ref: str(u.ref), problem: str(u.problem),
  }))
  return { alerts, total: num(r.total) ?? 0, verified: num(r.verified) ?? 0, unverified }
}

export function incidentFiltersToQuery(f: IncidentFilters) {
  return { system_type: f.systemType, building: f.building }
}

// ---- Freshness, data gaps, source liveness (UPPERCASE freshness states -> lowercase domain values) ----
import type { RawDataGap, RawDataGaps } from './models/data_gaps'
import type { RawFreshness, RawFreshnessItem, RawOpenGap } from './models/freshness'
import type { RawLiveness } from './models/liveness'

export type FreshnessState = 'fresh' | 'stale' | 'missing' | 'unknown'
export const FRESHNESS_STATES: FreshnessState[] = ['fresh', 'stale', 'missing', 'unknown']
export type RecordKind = 'event' | 'telemetry'
export type GapStatus = 'open'
/** Only "open" appears in the contract; add values here when the backend documents them. */
export const GAP_STATUSES: GapStatus[] = ['open']

export function normalizeFreshnessState(raw: string | null | undefined): FreshnessState {
  const v = typeof raw === 'string' ? raw.trim().toLowerCase() : ''
  return v === 'fresh' || v === 'stale' || v === 'missing' ? v : 'unknown'
}

/** Cause arrives UPPERCASE (only UNKNOWN has been seen); the domain value is lowercase. A missing cause reads as unknown. */
export const normalizeCause = (raw: string | null | undefined) =>
  typeof raw === 'string' && raw.trim() ? raw.trim().toLowerCase() : 'unknown'

const normalizeKind = (raw: unknown): RecordKind => (raw === 'event' ? 'event' : 'telemetry')
const strOrNull = (v: unknown): string | null => (typeof v === 'string' && v ? v : null)

export interface OpenGapSummary {
  gapStart: string
  detectedAt: string
  expectedIntervalSeconds: number | null
  openedInWorkHours: boolean
  cause: string
}

/** Series identity shared by freshness rows and gaps. `what` is the metric (telemetry) or event type (event). */
export interface SeriesRef {
  buildingCode: string
  sourceCode: string | null
  assetCode: string
  recordKind: RecordKind
  metricCode: string | null
  eventType: string | null
}

const seriesRef = (r: RawFreshnessItem | RawDataGap): SeriesRef => ({
  buildingCode: strOrNull(r.building_code) ?? '',
  sourceCode: strOrNull(r.source_code),
  assetCode: strOrNull(r.asset_code) ?? '',
  recordKind: normalizeKind(r.record_kind),
  metricCode: strOrNull(r.metric_code),
  eventType: strOrNull(r.event_type),
})
export const seriesWhat = (s: SeriesRef) => s.metricCode ?? s.eventType ?? ''
const seriesKey = (s: SeriesRef) => [s.buildingCode, s.assetCode, s.recordKind, seriesWhat(s)].join('|')
/** No id exists on gaps: a gap is identified by its series plus its start. Used in ?gap= and ?asset=. */
export const gapKey = (s: SeriesRef, gapStart: string) => `${seriesKey(s)}|${gapStart}`

export interface FreshnessItem extends SeriesRef {
  key: string
  state: FreshnessState
  /** null when the service has no observation time for the series. */
  lastObservedAt: string | null
  lastReceivedAt: string | null
  ageSeconds: number | null
  expectedIntervalSeconds: number | null
  evaluatedAt: string | null
  openGap: (OpenGapSummary & { key: string }) | null
}

export interface FreshnessPage {
  asOf: string | null
  evaluationAgeSeconds: number | null
  snapshotStale: boolean
  stateCounts: Record<FreshnessState, number>
  limit: number
  offset: number
  total: number
  /** Offset of the next page, null on the last page (as the service reports it). */
  nextOffset: number | null
  items: FreshnessItem[]
}

/** A timestamp that cannot be read is kept as the raw text so keys stay stable; display falls back to N/A. */
const isoText = (v: unknown): string => isoOpt(v) ?? (typeof v === 'string' ? v : '')

const normalizeOpenGap = (g: RawOpenGap): OpenGapSummary => ({
  gapStart: isoText(g.gap_start),
  detectedAt: isoText(g.detected_at),
  expectedIntervalSeconds: num(g.expected_interval_seconds),
  openedInWorkHours: g.opened_in_work_hours === true,
  cause: normalizeCause(g.cause),
})

export function normalizeFreshnessItem(r: RawFreshnessItem): FreshnessItem {
  const s = seriesRef(r)
  return {
    ...s,
    key: seriesKey(s),
    state: normalizeFreshnessState(r.freshness),
    lastObservedAt: isoOpt(r.last_observed_at) ?? null,
    lastReceivedAt: isoOpt(r.last_received_at) ?? null,
    ageSeconds: num(r.age_seconds),
    expectedIntervalSeconds: num(r.expected_interval_seconds),
    evaluatedAt: isoOpt(r.evaluated_at) ?? null,
    openGap: r.open_gap ? { ...normalizeOpenGap(r.open_gap), key: gapKey(s, isoText(r.open_gap.gap_start)) } : null,
  }
}

const rows = <T>(v: unknown): T[] => (Array.isArray(v) ? (v.filter((x) => x && typeof x === 'object') as T[]) : [])

export function normalizeFreshness(r: RawFreshness): FreshnessPage {
  const counts = Object.fromEntries(FRESHNESS_STATES.map((s) => [s, 0])) as Record<FreshnessState, number>
  for (const [k, v] of Object.entries(r.state_counts ?? {})) counts[normalizeFreshnessState(k)] += count(v)
  const items = rows<RawFreshnessItem>(r.items).map(normalizeFreshnessItem)
  return {
    asOf: isoOpt(r.evaluated_at) ?? null,
    evaluationAgeSeconds: num(r.evaluation_age_seconds),
    snapshotStale: r.snapshot_stale === true,
    stateCounts: counts,
    limit: count(r.limit, items.length),
    offset: count(r.offset),
    total: count(r.total, items.length),
    nextOffset: num(r.next_offset),
    items,
  }
}

export interface DataGap extends SeriesRef {
  key: string
  gapStart: string
  gapEnd: string | null
  detectedAt: string
  expectedIntervalSeconds: number | null
  openedInWorkHours: boolean
  /** Lowercase; `unknown` when missing. Values other than unknown have not been seen. */
  cause: string
  causeUpdatedAt: string | null
  closedBy: string | null
  closedAt: string | null
  lastEvaluatedAt: string | null
  causeHistory: unknown[]
}

export interface DataGapsPage {
  status: string
  limit: number
  offset: number
  total: number
  nextOffset: number | null
  /** No evaluation stamp or stale flag in this envelope: the newest `last_evaluated_at` on the page stands in. */
  asOf: string | undefined
  items: DataGap[]
}

export function normalizeDataGap(r: RawDataGap): DataGap {
  const s = seriesRef(r)
  return {
    ...s,
    key: gapKey(s, isoText(r.gap_start)),
    gapStart: isoText(r.gap_start),
    gapEnd: isoOpt(r.gap_end) ?? null,
    detectedAt: isoText(r.detected_at),
    expectedIntervalSeconds: num(r.expected_interval_seconds),
    openedInWorkHours: r.opened_in_work_hours === true,
    cause: normalizeCause(r.cause),
    causeUpdatedAt: isoOpt(r.cause_updated_at) ?? null,
    closedBy: strOrNull(r.closed_by),
    closedAt: isoOpt(r.closed_at) ?? null,
    lastEvaluatedAt: isoOpt(r.last_evaluated_at) ?? null,
    causeHistory: Array.isArray(r.cause_history) ? r.cause_history : [],
  }
}

export function normalizeDataGaps(r: RawDataGaps): DataGapsPage {
  const items = rows<RawDataGap>(r.items).map(normalizeDataGap)
  const asOf = items.flatMap((i) => (i.lastEvaluatedAt ? [i.lastEvaluatedAt] : [])).sort().at(-1)
  return {
    status: typeof r.status === 'string' ? r.status : '',
    limit: count(r.limit, items.length),
    offset: count(r.offset),
    total: count(r.total, items.length),
    nextOffset: num(r.next_offset),
    asOf,
    items,
  }
}

/** One liveness row exactly as the service sent it: the item shape has never been sampled, so no field is assumed. */
export type LivenessRow = Record<string, unknown>

export interface LivenessPage {
  /** null = no evaluation exists yet (the schema allows it). */
  asOf: string | null
  evaluationAgeSeconds: number | null
  snapshotStale: boolean
  limit: number
  offset: number
  total: number
  nextOffset: number | null
  items: LivenessRow[]
}

export function normalizeLiveness(r: RawLiveness): LivenessPage {
  const items = rows<LivenessRow>(r.items)
  return {
    asOf: isoOpt(r.evaluated_at) ?? null,
    evaluationAgeSeconds: num(r.evaluation_age_seconds),
    snapshotStale: r.snapshot_stale === true,
    limit: count(r.limit, items.length),
    offset: count(r.offset),
    total: count(r.total, items.length),
    nextOffset: num(r.next_offset),
    items,
  }
}

/** `building` is sent as the building code, exactly as the dashboard and incidents hooks do. */
interface ScopeFilters { systemType?: SystemType; building?: string; limit: number; offset: number }
export interface FreshnessFilters extends ScopeFilters { state?: FreshnessState; assetCode?: string }
export interface DataGapFilters extends ScopeFilters { status: GapStatus; assetCode?: string }
export type LivenessFilters = Omit<ScopeFilters, 'systemType'>

export const freshnessFiltersToQuery = (f: FreshnessFilters) => ({
  system_type: f.systemType,
  building: f.building,
  state: f.state?.toUpperCase(),
  asset_code: f.assetCode,
  limit: f.limit,
  offset: f.offset,
})
export const dataGapFiltersToQuery = (f: DataGapFilters) => ({
  status: f.status,
  system_type: f.systemType,
  building: f.building,
  asset_code: f.assetCode,
  limit: f.limit,
  offset: f.offset,
})
/** /sources/liveness does not accept system_type (contract/openapi.json), so it is never sent. */
export const livenessFiltersToQuery = (f: LivenessFilters) => ({
  building: f.building,
  limit: f.limit,
  offset: f.offset,
})

// ---- Chat: GET /chat/questions, POST /chat ----
import type { RawChatQuestions, RawChatReply, RawChatRequest, RawRequestDraft } from './models/chat'

export interface ChatQuestions { questions: string[]; extra: string[] }
const strings = (v: unknown): string[] => (Array.isArray(v) ? v.filter((x): x is string => typeof x === 'string' && x.trim() !== '') : [])
export const normalizeChatQuestions = (r: RawChatQuestions): ChatQuestions => ({ questions: strings(r?.questions), extra: strings(r?.extra) })

export interface ChatSource { ref: string; text: string }
/** Session context exactly as the service returned it. Opaque: never read, merged or edited, only sent back. */
export type ChatSessionState = Record<string, unknown> | null | undefined
export interface ChatReply {
  answer: string
  language: string
  source: string
  groundingPassed: boolean
  /** verified | general | clarification | fallback; null when absent (older replies). */
  groundingMode: string | null
  sources: ChatSource[]
  dataSufficient: boolean
  /** Unknown shape: render only through SafeValue. */
  window: unknown
  count: number | null
  sessionState: ChatSessionState
  /** Limitations of the deterministic result (analytics path); empty when the reply carries none. */
  limitations: string[]
  /** ISO time of the data behind the answer; null when the service says it has no reliable one or sent none. */
  dataAsOf: string | null
  /** Informational (MODEL_TOOL | DETERMINISTIC_FALLBACK); null when absent. */
  toolRouting: string | null
  /** Analytics result summary (status/completeness/total_rows) when the reply carries the analytics envelope. */
  result: { status: string | null; completeness: string | null; totalRows: number | null; truncated: boolean } | null
  /** Values for the request form (nothing is saved yet); null when the reply prepares none. */
  requestDraft: RawRequestDraft | null
}

/** Null-tolerant: a missing field never reaches the UI as undefined, and an unknown shape is never invented into a value. */
export function normalizeChatReply(r: RawChatReply): ChatReply {
  const res = r.result && typeof r.result === 'object' ? r.result : null
  return {
    answer: typeof r.answer === 'string' ? r.answer : '',
    language: strOrNull(r.language) ?? '',
    source: strOrNull(r.source) ?? '',
    // Missing grounding is "not passed": never assume a check that was not reported.
    groundingPassed: r.grounding?.passed === true,
    groundingMode: strOrNull(r.grounding?.mode),
    sources: (Array.isArray(r.sources) ? r.sources : []).filter((s) => s && typeof s === 'object')
      .map((s) => ({ ref: typeof s.ref === 'string' ? s.ref : '', text: typeof s.text === 'string' ? s.text : '' })),
    // Missing data_sufficient is "insufficient": never assume enough evidence.
    dataSufficient: r.data_sufficient === true,
    window: r.window ?? null,
    count: typeof r.count === 'number' ? r.count : null,
    // Exactly as returned (object, null or absent): the next request sends this reference unchanged.
    sessionState: r.session_state,
    limitations: strings(r.limitations),
    dataAsOf: strOrNull(r.data_as_of),
    toolRouting: strOrNull(r.tool_routing),
    result: res
      ? {
          status: strOrNull(res.status), completeness: strOrNull(res.completeness),
          totalRows: typeof res.total_rows === 'number' ? res.total_rows : null, truncated: res.truncated === true,
        }
      : null,
    requestDraft: r.request_draft && typeof r.request_draft === 'object' ? r.request_draft : null,
  }
}

export interface ChatSend { message: string; building?: string; hours?: number; sessionState?: ChatSessionState; history?: { role: 'user' | 'assistant'; content: string }[] }

/** `use_llm` is not sent. No system_type: POST /chat does not support it.
 *  `session_state` is passed through untouched: undefined is omitted by JSON, null stays null. */
export function chatSendToBody(s: ChatSend): RawChatRequest {
  return { message: s.message, building_code: s.building, hours: s.hours, session_state: s.sessionState, history: s.history }
}

export interface AnalyticsRun {
  analysis: import('./models/analytics').AnalysisType
  startDate: string
  endDate: string
  building?: string
  /** HH:MM or HH:MM:SS; sent for doors.after_hours only */
  after?: string
}

/** No system_type or hours. `after_local` goes only with doors.after_hours (the other analysis ignores it). */
export function analyticsToBody(r: AnalyticsRun): import('./models/analytics').RawAnalyticsRequest {
  const after = r.analysis === 'doors.after_hours' && r.after ? { after_local: r.after.length === 5 ? `${r.after}:00` : r.after } : {}
  return { analysis: r.analysis, start_date: r.startDate, end_date: r.endDate, ...(r.building ? { building_code: r.building } : {}), ...after }
}

// ---- Administration (DRAFT shapes, docs/draft-shapes.md "Admin") ----
import type {
  RawAccessBody, RawAuditEntry, RawInvitationResult, RawPerm, RawRole, RawScope, RawScopeOptions, RawUser, RawUserAccess,
} from './models/admin'
import { t } from '@/lib/i18n'

export type UserStatus = 'pending' | 'active' | 'disabled'
export const USER_STATUSES: UserStatus[] = ['pending', 'active', 'disabled']

/** null = all of that dimension. `system` is a DB code (send as is; label with systemDbLabel). An empty list means NO data access. */
export interface Scope { building: string | null; system: string | null }
export interface Permission { code: string; category: string; description: string; sensitive: boolean }
export interface Role {
  id: number
  name: string
  description: string | null
  isSystem: boolean
  createdAt: string
  permissionCodes: string[]
  scopes: Scope[]
}
export interface RoleRef { id: number; name: string }
export interface AdminUser {
  id: number
  email: string
  displayName: string
  /** Known values are UserStatus; anything else the server sends is kept as plain text (see isUserStatus). */
  status: string
  expiresAt: string | null
  createdAt: string
  lastLoginAt: string | null
  roles: RoleRef[]
  canDisable: boolean
  canDelete: boolean
  disabledAt: string | null
  /** Dashboards this account owns (deleting the account deletes them) and how many of those are shared with others. */
  dashboardsOwned: number
  dashboardsShared: number
}
export interface UserAccess {
  roleIds: number[]
  personal: { permissionCodes: string[]; scopes: Scope[] }
  effective: { permissions: string[]; scopes: Scope[] }
}
export interface ScopeOptions {
  buildings: { code: string; name: string }[]
  systemCodes: string[]
}
export interface AuditEntry {
  id: number
  occurredAt: string
  actorId: number | null
  actorEmail: string | null
  action: string
  targetType: string
  targetId: string
  detail: unknown
  sourceIp: string | null
}
export interface InvitationResult { userId: number; status: string; expiresAt: string | null; emailSent: boolean }

export const toScope = (r: RawScope): Scope => ({ building: r.building_code, system: r.system_type_code })
export const fromScope = (s: Scope): RawScope => ({ building_code: s.building, system_type_code: s.system })

export const normalizePermission = (r: RawPerm): Permission => ({
  code: r.permission_code, category: r.category, description: r.description, sensitive: r.is_sensitive,
})
export const normalizeRole = (r: RawRole): Role => ({
  id: r.role_id, name: r.name, description: r.description, isSystem: r.is_system, createdAt: r.created_at,
  permissionCodes: r.permission_codes, scopes: r.scopes.map(toScope),
})
/** Lower-cased and trimmed; an unknown or missing status is NOT mapped to a known one. */
export const normalizeUserStatus = (raw: string | null | undefined): string => (raw ?? '').trim().toLowerCase()
export const isUserStatus = (s: string): s is UserStatus => (USER_STATUSES as string[]).includes(s)
/** Tolerant of nulls the samples did not cover (no roles, never logged in, no expiry, empty name). */
export const normalizeAdminUser = (r: RawUser): AdminUser => ({
  id: r.user_id, email: r.email ?? '', displayName: r.display_name?.trim() || r.email || `#${r.user_id}`, status: normalizeUserStatus(r.status),
  expiresAt: r.expires_at ?? null, createdAt: r.created_at, lastLoginAt: r.last_login_at ?? null,
  roles: (r.roles ?? []).map((x) => ({ id: x.role_id, name: x.name })),
  canDisable: r.can_disable === true, canDelete: r.can_delete === true, disabledAt: r.disabled_at ?? null,
  dashboardsOwned: r.dashboards_owned, dashboardsShared: r.dashboards_shared,
})
export const normalizeUserAccess = (r: RawUserAccess): UserAccess => ({
  roleIds: r.role_ids,
  personal: { permissionCodes: r.personal.permission_codes, scopes: r.personal.scopes.map(toScope) },
  effective: { permissions: r.effective.permissions, scopes: r.effective.scopes.map(toScope) },
})
export const accessToBody = (a: { roleIds: number[]; permissionCodes: string[]; scopes: Scope[] }): RawAccessBody => ({
  role_ids: a.roleIds, personal: { permission_codes: a.permissionCodes, scopes: a.scopes.map(fromScope) },
})
export const normalizeScopeOptions = (r: RawScopeOptions): ScopeOptions => ({
  buildings: r.buildings.map((b) => ({ code: b.building_code, name: b.name })),
  systemCodes: r.system_types.map((s) => s.code),
})
export const normalizeAuditEntry = (r: RawAuditEntry): AuditEntry => ({
  id: r.audit_id, occurredAt: r.occurred_at, actorId: r.actor_user_id, actorEmail: r.actor_email, action: r.action,
  targetType: r.target_type, targetId: String(r.target_id), detail: r.detail, sourceIp: r.source_ip,
})
/** The invite link in the response is a secret and is deliberately not carried into the domain model. */
export const normalizeInvitation = (r: RawInvitationResult): InvitationResult => ({
  userId: r.user_id, status: normalizeUserStatus(r.status), expiresAt: r.expires_at ?? null, emailSent: r.email_status === 'sent',
})

/** System code from the admin endpoints (DB code) to a label. Unknown codes are shown as they are. */
export function systemDbLabel(code: string): string {
  const ui = systemFromDb(code)
  return ui ? t(`system.${ui}`) : code
}

export interface UserFilters { q: string; status?: UserStatus; limit: number; offset: number }
export function userFiltersToQuery(f: UserFilters) {
  return { q: f.q || undefined, status: f.status, limit: f.limit, offset: f.offset }
}

/** Dates are YYYY-MM-DD in the URL (local days); the backend gets ISO instants with timezone. */
/** The noisy audit action the "Hide access events" toggle excludes. The only place this code is spelled out. */
export const ACCESS_GRANTED_ACTION = 'api.access_granted' as const

export interface AuditFilters {
  action?: string
  /** Server-side exclusion (repeatable `exclude_action`). Never filter rows client-side: it breaks total and paging. */
  excludeAction?: string[]
  actorId?: number
  targetType?: string
  targetId?: string
  after?: string
  before?: string
  limit: number
  offset: number
}
export const auditRangeInvalid = (f: Pick<AuditFilters, 'after' | 'before'>) => !!f.after && !!f.before && f.after > f.before
export function auditFiltersToQuery(f: AuditFilters) {
  return {
    action: f.action,
    exclude_action: f.excludeAction?.length ? f.excludeAction : undefined,
    actor_user_id: f.actorId,
    target_type: f.targetType,
    target_id: f.targetId,
    occurred_after: f.after ? new Date(`${f.after}T00:00:00`).toISOString() : undefined,
    occurred_before: f.before ? new Date(`${f.before}T23:59:59.999`).toISOString() : undefined,
    limit: f.limit,
    offset: f.offset,
  }
}

// ---- Dashboard builder: layout and widget catalogue (GETs sample-verified, writes not) ----
import type { RawDashboardDetail, RawDashboardGrants, RawDashboardList, RawShareTargets, RawDashboardSummary, RawLayout, RawLayoutResponse, RawLayoutWidget, RawWidgetCatalog } from './models/dashboardBuilder'

/** Config values are stored as the server sent them. `systemCode` is a DB code (NETWORKING), which the server canonicalizes. */
export interface WidgetConfig { buildingCode?: string; systemCode?: string; hours?: number; /** Custom title of this placement (layout version 2). */ title?: string; /** Config keys this app does not know; sent back unchanged. */ extra?: Record<string, unknown> }
/**
 * One placed widget. `type` is the kind of widget (a key of WIDGETS and of the catalogue); `instanceId` names this placement,
 * so the same type can be placed more than once. Everything that edits, keys or looks up a placement uses `instanceId`.
 */
export interface LayoutWidget { instanceId: string; type: string; x: number; y: number; w: number; h: number; config: WidgetConfig }
/** A dashboard's own saved filters: the starting values when it is opened (the address can override them). `systemCode` is a DB code. */
export interface LayoutFilters { hours?: number; buildingCode?: string; systemCode?: string }
/** `theme` belongs to the server and the ThemeToggle: carried through untouched. The server always answers version 2; a role default is still version 1. */
export interface Layout { version: number; theme: string; widgets: LayoutWidget[]; filters: LayoutFilters }
export type LayoutSource = 'custom' | 'default'
export interface LayoutResult { layout: Layout; source: LayoutSource }
export interface CatalogScope { buildingId: number | null; buildingCode: string | null; systemCode: string | null }
export interface CatalogWidget { id: string; title: string; requiredPermission: string; scopes: CatalogScope[] }

export const HOURS_CHOICES = [6, 12, 24, 48, 168]

const normalizeWidget = (w: RawLayoutWidget): LayoutWidget => {
  const { building_code, system_type, hours, title, ...rest } = w.config ?? {}
  return {
    // A version 1 layout has no instance id: the widget type was its identity, and stays the instance id when it is saved.
    instanceId: w.instance_id || w.widget_id, type: w.widget_id, x: w.x, y: w.y, w: w.w, h: w.h,
    config: {
      buildingCode: (building_code as string | null | undefined) ?? undefined,
      systemCode: (system_type as string | null | undefined) ?? undefined,
      hours: (hours as number | null | undefined) ?? undefined,
      title: typeof title === 'string' && title ? title : undefined,
      ...(Object.keys(rest).length ? { extra: rest } : {}),
    },
  }
}
const normalizeFilters = (f: RawLayout['filters']): LayoutFilters => ({
  hours: f?.hours ?? undefined, buildingCode: f?.building_code ?? undefined, systemCode: f?.system_type ?? undefined,
})
export const normalizeLayout = (r: RawLayout): Layout => ({
  version: r.version, theme: r.theme, widgets: r.widgets.map(normalizeWidget), filters: normalizeFilters(r.filters),
})
export const normalizeLayoutResult = (r: RawLayoutResponse): LayoutResult => ({
  layout: normalizeLayout(r.layout),
  // Only 'role_default' is sample-verified; the saved-layout value ('user') is not. Anything else that is present means a saved layout.
  source: r.source && r.source !== 'role_default' ? 'custom' : 'default', // absent (GET /layout/default) = default
})
/** Back to the wire shape; empty config keys are omitted (the server rejects extra fields). Always version 2 (instance ids, titles, filters). */
export const fromLayout = (l: Layout): RawLayout => ({
  version: 2,
  theme: l.theme,
  widgets: l.widgets.map((w) => ({
    widget_id: w.type, instance_id: w.instanceId, x: w.x, y: w.y, w: w.w, h: w.h,
    config: {
      ...w.config.extra,
      ...(w.config.buildingCode ? { building_code: w.config.buildingCode } : {}),
      ...(w.config.systemCode ? { system_type: w.config.systemCode } : {}),
      ...(w.config.hours ? { hours: w.config.hours } : {}),
      ...(w.config.title ? { title: w.config.title } : {}),
    },
  })),
  filters: {
    ...(l.filters.hours ? { hours: l.filters.hours } : {}),
    ...(l.filters.buildingCode ? { building_code: l.filters.buildingCode } : {}),
    ...(l.filters.systemCode ? { system_type: l.filters.systemCode } : {}),
  },
})

// ---- Multiple dashboards: the user's own named dashboards ----
export type DashboardAccess = 'owner' | 'edit' | 'view'
export interface DashboardInfo {
  id: number; name: string; description: string | null; isDefault: boolean; createdAt: string; updatedAt: string
  /** The signed-in user's own access to it. Only an owner can rename, delete, reset or share. */
  access: DashboardAccess
  ownerName: string | null
  /** Layout version, sent back as If-Match on save. */
  version: number
  /** Owner only: people and roles it is shared with. */
  sharedWithCount: number
}
export interface DashboardList { dashboards: DashboardInfo[]; defaultId: number | null; max: number }
export interface DashboardView { info: DashboardInfo; layout: Layout; hiddenWidgetCount: number }
export const normalizeDashboardInfo = (r: RawDashboardSummary): DashboardInfo => ({
  id: r.dashboard_id, name: r.name, description: r.description ?? null, isDefault: r.is_default, createdAt: r.created_at, updatedAt: r.updated_at,
  access: r.access ?? 'owner', ownerName: r.owner_name ?? null, version: r.version ?? 1, sharedWithCount: r.shared_with_count ?? 0,
})
/** Dashboards you own count toward your limit and are the only ones you can rename, delete or share. */
export const isOwned = (d: Pick<DashboardInfo, 'access'>) => d.access === 'owner'
export const normalizeDashboardList = (r: RawDashboardList): DashboardList => ({
  dashboards: r.dashboards.map(normalizeDashboardInfo), defaultId: r.default_dashboard_id, max: r.max_dashboards,
})
export const normalizeDashboardView = (r: RawDashboardDetail): DashboardView =>
  ({ info: normalizeDashboardInfo(r.dashboard), layout: normalizeLayout(r.layout), hiddenWidgetCount: r.hidden_widget_count ?? 0 })

export interface DashboardGrant { id: number; type: 'user' | 'role'; targetId: number; name: string; email: string | null; access: 'view' | 'edit' }
export interface DashboardGrants { grants: DashboardGrant[]; max: number }
export const normalizeGrants = (r: RawDashboardGrants): DashboardGrants => ({
  grants: r.grants.map((g) => ({ id: g.grant_id, type: g.grantee_type, targetId: g.grantee_id, name: g.name ?? '', email: g.email ?? null, access: g.access })),
  max: r.max_grants,
})
export interface ShareTargets {
  users: { id: number; name: string; email: string }[]
  roles: { id: number; name: string }[]
}
export const normalizeShareTargets = (r: RawShareTargets): ShareTargets => ({
  users: r.users.map((u) => ({ id: u.user_id, name: u.display_name, email: u.email })),
  roles: r.roles.map((x) => ({ id: x.role_id, name: x.name })),
})
export const normalizeCatalog = (r: RawWidgetCatalog): CatalogWidget[] =>
  r.widgets.map((w) => ({
    id: w.widget_id, title: w.title, requiredPermission: w.required_permission,
    scopes: w.scopes.map((s) => ({ buildingId: s.building_id, buildingCode: s.building_code, systemCode: s.system_type })),
  }))

/** A widget's own hours/building/system replace the global filters for that widget only. */
export function widgetFilters(config: WidgetConfig, global: DashboardFilters): DashboardFilters {
  return {
    hours: config.hours ?? global.hours,
    building: config.buildingCode ?? global.building,
    systemType: (config.systemCode ? systemFromDb(config.systemCode) : undefined) ?? global.systemType,
  }
}
export const hasOverrides = (c: WidgetConfig) => !!(c.hours || c.buildingCode || c.systemCode)

// ---- Session: GET /auth/me ----
import type { AuthMe as RawAuthMe, AuthMeScope } from './models/auth_me'

export interface Me {
  kind: string
  /** null when auth is disabled (anonymous). */
  user_id: number | null
  email: string
  /** '' when the server sent null: show the email instead. */
  display_name: string
  roles: string[] | null
  /** Permission codes from effective.permissions; [] when absent. "*" means everything. */
  permissions: string[]
  scopes: AuthMeScope[]
  /** True when the backend runs without auth: every action is allowed client-side. */
  authDisabled: boolean
  /** DRAFT: null = every module enabled (field absent today). */
  enabledModules: string[] | null
  auth_provider?: string | null
}

export function normalizeMe(r: RawAuthMe): Me {
  if ('auth_disabled' in r) {
    return { kind: r.kind, user_id: null, email: '', display_name: '', roles: null, permissions: [], scopes: [], authDisabled: true, enabledModules: null }
  }
  return {
    kind: r.kind,
    user_id: r.user_id,
    email: r.email ?? '',
    display_name: typeof r.display_name === 'string' ? r.display_name.trim() : '',
    roles: Array.isArray(r.roles) ? r.roles.filter((x): x is string => typeof x === 'string') : null,
    permissions: Array.isArray(r.effective?.permissions) ? r.effective.permissions : [],
    scopes: Array.isArray(r.effective?.scopes) ? r.effective.scopes : [],
    authDisabled: false,
    enabledModules: Array.isArray(r.enabledModules) ? r.enabledModules.filter((m) => typeof m === 'string') : null,
    auth_provider: r.auth_provider,
  }
}

// ---- Analytics result (sample-verified envelope: docs/contract-refresh.md "Analytics sample-verified drift") ----
import { ANALYSIS_TYPES, type AnalysisType, type RawAnalyticsResult } from './models/analytics'

export type AnalyticsColumnType = 'string' | 'integer' | 'datetime' | 'array' | 'other'
export interface AnalyticsColumn { key: string; type: AnalyticsColumnType }
export interface EvidenceRef { sourceCode: string; sourceEventId: string }

export interface AnalyticsResult {
  resultId: string
  traceId: string
  queryVersion: string
  tool: string
  /** The known analysis for `tool`, or null for a tool this build does not know (it still renders from `columns`). */
  analysis: AnalysisType | null
  start: string
  end: string
  /** null = all buildings */
  building: string | null
  systems: string[]
  generatedAt: string
  status: string | null
  quality: string | null
  /** True only when the service said so (`complete === true`). Null/absent/UNKNOWN = not confirmed. */
  completeConfirmed: boolean
  truncated: boolean
  totalRows: number
  columns: AnalyticsColumn[]
  rows: Record<string, unknown>[]
  limitations: string[]
  /** Matches the verified shape for a known tool: the only case where Export is enabled. */
  verified: boolean
}

/** Columns the samples showed per tool (doors: columns only, its rows were empty in the sample). */
const VERIFIED_COLUMNS: Record<AnalysisType, Record<string, AnalyticsColumnType>> = {
  'doors.after_hours': { building_code: 'string', door: 'string', location: 'string', observed_at_local: 'datetime', timezone: 'string', evidence_refs: 'array' },
  'devices.offline_frequency': { building_code: 'string', device: 'string', offline_incidents: 'integer', evidence_refs: 'array' },
}

const isObj = (v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null && !Array.isArray(v)
const COLUMN_TYPES: readonly string[] = ['string', 'integer', 'datetime', 'array']

export function evidenceRefs(v: unknown): EvidenceRef[] {
  if (!Array.isArray(v)) return []
  return v.filter(isObj).map((r) => ({
    sourceCode: r.source_code == null ? '' : String(r.source_code),
    sourceEventId: r.source_event_id == null ? '' : String(r.source_event_id),
  }))
}

/** null = the response is not an analytics envelope at all (the screen then falls back to raw data, export off). Extra fields never throw. */
export function normalizeAnalyticsResult(raw: unknown): AnalyticsResult | null {
  if (!isObj(raw)) return null
  const r = raw as Partial<RawAnalyticsResult> & Record<string, unknown>
  if (typeof r.tool !== 'string' || !Array.isArray(r.columns) || !Array.isArray(r.rows) || !isObj(r.parameters)) return null
  const columns: AnalyticsColumn[] = []
  for (const c of r.columns) {
    if (!isObj(c) || typeof c.key !== 'string') return null
    const type = typeof c.type === 'string' && COLUMN_TYPES.includes(c.type) ? (c.type as AnalyticsColumnType) : 'other'
    columns.push({ key: c.key, type })
  }
  const rows = r.rows.filter(isObj)
  const p = r.parameters
  const analysis = ANALYSIS_TYPES.find((a) => a === r.tool) ?? null
  const totalRows = typeof r.total_rows === 'number' ? r.total_rows : rows.length
  const str = (v: unknown) => (typeof v === 'string' ? v : '')
  const known = analysis ? VERIFIED_COLUMNS[analysis] : null
  const verified =
    !!known &&
    rows.length === r.rows.length &&
    typeof r.total_rows === 'number' &&
    typeof r.truncated === 'boolean' &&
    typeof p.start_date === 'string' &&
    typeof p.end_date === 'string' &&
    Object.entries(known).every(([k, ty]) => columns.some((c) => c.key === k && c.type === ty))
  return {
    resultId: str(r.result_id),
    traceId: str(r.trace_id),
    queryVersion: str(r.query_version),
    tool: r.tool,
    analysis,
    start: str(p.start_date),
    end: str(p.end_date),
    building: typeof p.building_code === 'string' ? p.building_code : null,
    systems: Array.isArray(p.systems) ? p.systems.filter((s): s is string => typeof s === 'string') : [],
    generatedAt: str(r.generated_at),
    status: typeof r.status === 'string' ? r.status : null,
    quality: typeof r.quality === 'string' ? r.quality : null,
    completeConfirmed: r.complete === true,
    truncated: r.truncated === true,
    totalRows,
    columns,
    rows,
    limitations: Array.isArray(r.limitations) ? r.limitations.filter((s): s is string => typeof s === 'string') : [],
    verified,
  }
}
