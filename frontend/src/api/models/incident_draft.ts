// DRAFT, not verified against the backend. Hand-written, NOT generated from a real sample.
// Shapes for GET /incidents/{id}, GET /incidents/{id}/evidence and the response of POST /incidents/{id}/status.
// See docs/draft-shapes.md. Replace with a real model (and delete this file) when samples arrive.
import type { AlertEvidence, RawAlert } from './alert_detail'
import type { Incident } from './incidents'

/** Incident list item plus the alerts (real Alert shape) whose ids appear in `alert_ids`. */
export type RawIncidentDetail = Incident & { alerts: RawAlert[] }
/** Same shape as `evidence` in GET /alerts/{id}. */
export type RawIncidentEvidence = AlertEvidence | null
/** The updated incident list item. */
export type RawIncidentStatusResponse = Incident
