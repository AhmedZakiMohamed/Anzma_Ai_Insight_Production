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

export type AlertStatus = IncidentStatus
export type DetectionMethod = 'threshold' | 'anomaly'

export interface Alert {
  id: number
  ruleId: string
  detectionMethod: DetectionMethod
  severity: Severity
  status: AlertStatus
  title: string
  summary: string
  firstTs: string
  lastTs: string
  detectedTs: string
  incidentId: number | null
  assetId: number
  assetName: string
  zone: string
  systemType: SystemType
}

export interface AlertDetail extends Alert {
  evidence: AlertEvidence | null
  explanation: string | Record<string, unknown> | null
  explanationSource: string | null
}

export interface AlertFilters {
  severity?: Severity
  status?: AlertStatus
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

export function normalizeAlert(r: RawAlert): Alert {
  return {
    id: r.id,
    ruleId: r.rule_id,
    detectionMethod: r.detection_method.toLowerCase() === 'anomaly' ? 'anomaly' : 'threshold',
    severity: normalizeSeverity(r.severity),
    status: normalizeStatus(r.status),
    title: r.title,
    summary: r.summary,
    firstTs: r.first_ts,
    lastTs: r.last_ts,
    detectedTs: r.detected_ts,
    incidentId: r.incident_id,
    assetId: r.asset_id,
    assetName: r.asset_name,
    zone: r.zone,
    systemType: r.system_type,
  }
}

export function normalizeAlertDetail(r: RawAlertDetail): AlertDetail {
  return {
    ...normalizeAlert(r),
    evidence: r.evidence,
    explanation: r.explanation,
    explanationSource: r.explanation_source,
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
const iso = (v: string | Date) => new Date(v).toISOString()

export function normalizeHealth(raw: string): HealthStatus {
  const v = raw.toLowerCase()
  return v === 'critical' || v === 'warning' || v === 'ok' ? v : 'unknown'
}

const toSystem = (raw: string): SystemType => systemFromDb(raw) ?? (raw as SystemType)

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
  systemType: SystemType
  resolved: number
  warning: number
  critical: number
  info: number
}
export interface Overview {
  asOf: string
  hours: number
  systems: SystemHealth[]
  kpis: Kpi[]
  incidentBars: IncidentBar[]
}

export function normalizeOverview(r: DashboardOverview): Overview {
  return {
    asOf: iso(r.window.to),
    hours: r.window.hours,
    systems: r.systems.map((s) => ({
      type: toSystem(s.type),
      status: normalizeHealth(s.status),
      assets: s.assets,
      ok: s.ok,
      warning: s.warning,
      critical: s.critical,
      noData: s.no_data,
      unknown: s.unknown,
    })),
    // The contract allows a null value (metric not reported for the selected systems).
    kpis: r.kpis.map((k) => ({ ...k, value: k.value as number | null })),
    incidentBars: r.incident_bars.map((b) => ({
      assetId: b.asset_id,
      assetName: b.asset_name,
      systemType: toSystem(b.system_type),
      resolved: b.resolved,
      warning: b.warning,
      critical: b.critical,
      info: b.info,
    })),
  }
}

export interface Trends {
  asOf: string
  hours: number
  buckets: string[]
  eventsBySystem: Record<SystemType, number[]>
  hvacAvgTemp: (number | null)[]
  bandwidthAvg: (number | null)[]
  bandwidthPeak: (number | null)[]
  bandwidthUnit: string
  accessDenied: number[]
  topAssets: { label: string; value: number }[]
}

export function normalizeTrends(r: DashboardTrends): Trends {
  const events = Object.fromEntries(
    SYSTEM_TYPES.map((s) => [s, r.events_by_system[s] ?? []]),
  ) as Record<SystemType, number[]>
  return {
    asOf: iso(r.window.to),
    hours: r.window.hours,
    buckets: r.buckets.map(iso),
    eventsBySystem: events,
    hvacAvgTemp: r.hvac_avg_temp as (number | null)[],
    bandwidthAvg: r.bandwidth_avg as (number | null)[],
    bandwidthPeak: r.bandwidth_peak as (number | null)[],
    bandwidthUnit: r.bandwidth_unit,
    accessDenied: r.access_denied,
    topAssets: r.top_assets.labels.map((label, i) => ({ label, value: r.top_assets.values[i] ?? 0 })),
  }
}

export interface FilterOptions {
  systems: { code: SystemType; assets: number }[]
  buildings: { id: number; code: string; name: string }[]
}

export function normalizeDashboardFilters(r: DashboardFiltersResponse): FilterOptions {
  return {
    systems: r.systems.flatMap((s) => {
      const code = systemFromDb(s.code)
      return code ? [{ code, assets: s.assets }] : []
    }),
    buildings: r.buildings.map((b) => ({ id: b.building_id, code: b.building_code, name: b.name })),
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
  floor: number
  zone: string
  status: HealthStatus
  reason: string
  events: number
  faults: number
  warnings: number
  criticals: number
  activeCriticals: number
  lastSeen: string
}

export interface EquipmentHealthData {
  asOf: string
  hours: number
  items: EquipmentItem[]
}

export function normalizeEquipmentHealth(r: RawEquipmentHealth): EquipmentHealthData {
  return {
    asOf: iso(r.window.to),
    hours: r.window.hours,
    items: r.items.map((i) => ({
      assetId: i.asset_id,
      name: i.name,
      systemType: toSystem(i.system_type),
      building: i.building,
      floor: i.floor,
      zone: i.zone,
      status: normalizeHealth(i.status),
      reason: i.reason,
      events: i.events,
      faults: i.faults,
      warnings: i.warnings,
      criticals: i.criticals,
      activeCriticals: i.active_criticals,
      lastSeen: iso(i.last_seen),
    })),
  }
}

// ---- Incidents: GET /incidents (real sample), detail/evidence/status (shapes from backend code, see docs/draft-shapes.md) ----
import type { Incident as RawIncident } from './models/incidents'
import type { RawIncidentDetail } from './models/incident_draft'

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

export function normalizeIncident(r: RawIncident): Incident {
  return {
    id: r.id,
    title: r.title,
    severity: normalizeSeverity(r.severity),
    status: normalizeStatus(r.status),
    firstTs: iso(r.first_ts),
    lastTs: iso(r.last_ts),
    groupingRule: r.grouping_rule,
    locationId: r.location_id,
    zone: r.zone,
    building: r.building,
    alertIds: r.alert_ids,
    rank: r.rank,
  }
}

export function normalizeIncidentDetail(r: RawIncidentDetail): IncidentDetail {
  return normalizeIncident(r)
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

export function normalizeFreshnessState(raw: string): FreshnessState {
  const v = raw.toLowerCase()
  return v === 'fresh' || v === 'stale' || v === 'missing' ? v : 'unknown'
}

/** Cause arrives UPPERCASE (only UNKNOWN has been seen); the domain value is lowercase. */
export const normalizeCause = (raw: string) => raw.toLowerCase()

export interface OpenGapSummary {
  gapStart: string
  detectedAt: string
  expectedIntervalSeconds: number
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
  buildingCode: r.building_code,
  sourceCode: r.source_code,
  assetCode: r.asset_code,
  recordKind: r.record_kind,
  metricCode: r.metric_code,
  eventType: r.event_type,
})
export const seriesWhat = (s: SeriesRef) => s.metricCode ?? s.eventType ?? ''
const seriesKey = (s: SeriesRef) => [s.buildingCode, s.assetCode, s.recordKind, seriesWhat(s)].join('|')
/** No id exists on gaps: a gap is identified by its series plus its start. Used in ?gap= and ?asset=. */
export const gapKey = (s: SeriesRef, gapStart: string) => `${seriesKey(s)}|${gapStart}`

export interface FreshnessItem extends SeriesRef {
  key: string
  state: FreshnessState
  lastObservedAt: string
  lastReceivedAt: string | null
  ageSeconds: number
  expectedIntervalSeconds: number
  evaluatedAt: string
  openGap: (OpenGapSummary & { key: string }) | null
}

export interface FreshnessPage {
  asOf: string
  evaluationAgeSeconds: number
  snapshotStale: boolean
  stateCounts: Record<FreshnessState, number>
  limit: number
  offset: number
  total: number
  items: FreshnessItem[]
}

const normalizeOpenGap = (g: RawOpenGap): OpenGapSummary => ({
  gapStart: iso(g.gap_start),
  detectedAt: iso(g.detected_at),
  expectedIntervalSeconds: g.expected_interval_seconds,
  openedInWorkHours: g.opened_in_work_hours,
  cause: normalizeCause(g.cause),
})

export function normalizeFreshnessItem(r: RawFreshnessItem): FreshnessItem {
  const s = seriesRef(r)
  return {
    ...s,
    key: seriesKey(s),
    state: normalizeFreshnessState(r.freshness),
    lastObservedAt: iso(r.last_observed_at),
    lastReceivedAt: r.last_received_at ? iso(r.last_received_at) : null,
    ageSeconds: r.age_seconds,
    expectedIntervalSeconds: r.expected_interval_seconds,
    evaluatedAt: iso(r.evaluated_at),
    openGap: r.open_gap ? { ...normalizeOpenGap(r.open_gap), key: gapKey(s, iso(r.open_gap.gap_start)) } : null,
  }
}

export function normalizeFreshness(r: RawFreshness): FreshnessPage {
  const counts = Object.fromEntries(FRESHNESS_STATES.map((s) => [s, 0])) as Record<FreshnessState, number>
  for (const [k, v] of Object.entries(r.state_counts)) counts[normalizeFreshnessState(k)] += v
  return {
    asOf: iso(r.evaluated_at),
    evaluationAgeSeconds: r.evaluation_age_seconds,
    snapshotStale: r.snapshot_stale,
    stateCounts: counts,
    limit: r.limit,
    offset: r.offset,
    total: r.total,
    items: r.items.map(normalizeFreshnessItem),
  }
}

export interface DataGap extends SeriesRef {
  key: string
  gapStart: string
  gapEnd: string | null
  detectedAt: string
  expectedIntervalSeconds: number
  openedInWorkHours: boolean
  cause: string
  causeUpdatedAt: string
  closedBy: string | null
  closedAt: string | null
  lastEvaluatedAt: string
  causeHistory: unknown[]
}

export interface DataGapsPage {
  status: string
  limit: number
  offset: number
  total: number
  /** No evaluation stamp or stale flag in this envelope: the newest `last_evaluated_at` on the page stands in. */
  asOf: string | undefined
  items: DataGap[]
}

export function normalizeDataGap(r: RawDataGap): DataGap {
  const s = seriesRef(r)
  return {
    ...s,
    key: gapKey(s, iso(r.gap_start)),
    gapStart: iso(r.gap_start),
    gapEnd: r.gap_end ? iso(r.gap_end) : null,
    detectedAt: iso(r.detected_at),
    expectedIntervalSeconds: r.expected_interval_seconds,
    openedInWorkHours: r.opened_in_work_hours,
    cause: normalizeCause(r.cause),
    causeUpdatedAt: iso(r.cause_updated_at),
    closedBy: r.closed_by,
    closedAt: r.closed_at ? iso(r.closed_at) : null,
    lastEvaluatedAt: iso(r.last_evaluated_at),
    causeHistory: r.cause_history,
  }
}

export function normalizeDataGaps(r: RawDataGaps): DataGapsPage {
  const items = r.items.map(normalizeDataGap)
  const asOf = items.map((i) => i.lastEvaluatedAt).sort().at(-1)
  return { status: r.status, limit: r.limit, offset: r.offset, total: r.total, asOf, items }
}

export interface LivenessPage {
  asOf: string
  evaluationAgeSeconds: number
  snapshotStale: boolean
  total: number
}

/** Per-item shape is unknown, so only the envelope is mapped. */
export function normalizeLiveness(r: RawLiveness): LivenessPage {
  return { asOf: iso(r.evaluated_at), evaluationAgeSeconds: r.evaluation_age_seconds, snapshotStale: r.snapshot_stale, total: r.total }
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
import type { RawChatQuestions, RawChatReply, RawChatRequest } from './models/chat'

export interface ChatQuestions { questions: string[]; extra: string[] }
export const normalizeChatQuestions = (r: RawChatQuestions): ChatQuestions => ({ questions: r.questions, extra: r.extra })

export interface ChatSource { ref: string; text: string }
export interface ChatReply {
  answer: string
  language: string
  source: string
  groundingPassed: boolean
  sources: ChatSource[]
  dataSufficient: boolean
  /** Unknown shape: render only through SafeValue. */
  window: unknown
  count: number | null
  /** Unknown shape: never rendered, only sent back with the next message. */
  sessionState: Record<string, unknown>
}

export function normalizeChatReply(r: RawChatReply): ChatReply {
  return {
    answer: r.answer,
    language: r.language,
    source: r.source,
    groundingPassed: r.grounding.passed,
    sources: r.sources,
    dataSufficient: r.data_sufficient,
    window: r.window,
    count: r.count,
    sessionState: r.session_state,
  }
}

export interface ChatSend { message: string; building?: string; hours?: number; sessionState?: Record<string, unknown> }

/** `history` and `use_llm` are not sent (history item shape unverified). No system_type: POST /chat does not support it. */
export function chatSendToBody(s: ChatSend): RawChatRequest {
  return { message: s.message, building_code: s.building, hours: s.hours, session_state: s.sessionState }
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
import type { RawLayout, RawLayoutResponse, RawLayoutWidget, RawWidgetCatalog } from './models/dashboardBuilder'

/** Config values are stored as the server sent them. `systemCode` is a DB code (NETWORKING), which the server canonicalizes. */
export interface WidgetConfig { buildingCode?: string; systemCode?: string; hours?: number; /** Config keys this app does not know; sent back unchanged. */ extra?: Record<string, unknown> }
export interface LayoutWidget { id: string; x: number; y: number; w: number; h: number; config: WidgetConfig }
/** `theme` and `version` belong to the server and the ThemeToggle: carried through untouched. */
export interface Layout { version: number; theme: string; widgets: LayoutWidget[] }
export type LayoutSource = 'custom' | 'default'
export interface LayoutResult { layout: Layout; source: LayoutSource }
export interface CatalogScope { buildingId: number | null; buildingCode: string | null; systemCode: string | null }
export interface CatalogWidget { id: string; title: string; requiredPermission: string; scopes: CatalogScope[] }

export const HOURS_CHOICES = [6, 12, 24, 48, 168]

const normalizeWidget = (w: RawLayoutWidget): LayoutWidget => {
  const { building_code, system_type, hours, ...rest } = w.config ?? {}
  return {
    id: w.widget_id, x: w.x, y: w.y, w: w.w, h: w.h,
    config: {
      buildingCode: (building_code as string | null | undefined) ?? undefined,
      systemCode: (system_type as string | null | undefined) ?? undefined,
      hours: (hours as number | null | undefined) ?? undefined,
      ...(Object.keys(rest).length ? { extra: rest } : {}),
    },
  }
}
export const normalizeLayout = (r: RawLayout): Layout => ({ version: r.version, theme: r.theme, widgets: r.widgets.map(normalizeWidget) })
export const normalizeLayoutResult = (r: RawLayoutResponse): LayoutResult => ({
  layout: normalizeLayout(r.layout),
  // Only 'role_default' is sample-verified; the saved-layout value ('user') is not. Anything else that is present means a saved layout.
  source: r.source && r.source !== 'role_default' ? 'custom' : 'default', // absent (GET /layout/default) = default
})
/** Back to the wire shape; empty config keys are omitted (the server rejects extra fields). */
export const fromLayout = (l: Layout): RawLayout => ({
  version: l.version,
  theme: l.theme,
  widgets: l.widgets.map((w) => ({
    widget_id: w.id, x: w.x, y: w.y, w: w.w, h: w.h,
    config: {
      ...w.config.extra,
      ...(w.config.buildingCode ? { building_code: w.config.buildingCode } : {}),
      ...(w.config.systemCode ? { system_type: w.config.systemCode } : {}),
      ...(w.config.hours ? { hours: w.config.hours } : {}),
    },
  })),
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
    email: r.email,
    display_name: r.display_name,
    roles: Array.isArray(r.roles) ? r.roles : null,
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
