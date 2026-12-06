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
