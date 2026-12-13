// Shapes of GET /incidents/{id}, GET /incidents/{id}/evidence and the POST /incidents/{id}/status response.
// Derived from the backend CODE (app/boxes/alerts/impl/incident_engine.py get_incident, app/boxes/analytics/impl/evidence/evidence.py
// incident_evidence), NOT from a captured sample: the only sample was an AUTHZ_UNAVAILABLE error. Re-check against a real response.
import type { AlertEvent } from './alert_detail'
import type { Incident } from './incidents'

export interface RawRecommendedAction { id: string; priority: number; text: string; alert_ids: number[] }
/** The list item plus `recommended_actions`. There is NO `alerts` array: the alerts are only referenced by `alert_ids`. */
export type RawIncidentDetail = Incident & { recommended_actions: RawRecommendedAction[] }

export type RawIncidentEvent = AlertEvent & { verified: boolean; problem: string | null }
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
/** The updated incident (list item plus `recommended_actions`). */
export type RawIncidentStatusResponse = Incident
