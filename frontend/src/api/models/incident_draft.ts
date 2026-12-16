// GET /incidents/{id}, GET /incidents/{id}/evidence and the POST /incidents/{id}/status response.
// Success samples exist for the detail and evidence reads (p2_incident, p2_incident_evidence); both hold empty `events` and
// empty `recommended_actions`, so those item shapes come from the OpenAPI descriptions only. The status response was never
// sampled (writes are not captured) and the frontend does not read it: it refetches instead.
import type { Incident } from './incidents'

export interface RawRecommendedAction { id: string; priority: number; text: string; alert_ids: number[] }
/** The list item plus `recommended_actions`. There is NO `alerts` array: the alerts are only referenced by `alert_ids`. */
export type RawIncidentDetail = Incident & { recommended_actions: RawRecommendedAction[] }

/** Event rows are open objects (OpenAPI): source, record_id, event_id/telemetry_id, ts, event_type, value, unit, details, ref, verified, problem. */
export type RawIncidentEvent = Record<string, unknown>
export interface RawIncidentAlertEvidence {
  alert_id: number
  rule_id: string
  evidence_count: number
  events: RawIncidentEvent[]
  facts: Record<string, unknown>
}
/** Evidence of every alert of the incident, each row re-verified against the fact tables. */
export interface RawIncidentEvidence {
  incident_id: number
  alerts: RawIncidentAlertEvidence[]
  total: number
  verified: number
  unverified: { alert_id: number; ref: string; problem: string }[]
}
/** The updated incident (same shape as the detail). Not read by the frontend. */
export type RawIncidentStatusResponse = RawIncidentDetail
