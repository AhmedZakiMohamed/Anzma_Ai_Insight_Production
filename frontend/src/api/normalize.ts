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
