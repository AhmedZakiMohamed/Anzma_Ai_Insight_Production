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
