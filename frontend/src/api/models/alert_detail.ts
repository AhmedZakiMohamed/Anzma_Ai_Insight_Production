// From contract/samples/alert_detail.json and docs/frontend-contract.md (raw, UPPERCASE casing).
import type { Item } from './alerts'

export interface AlertEvent {
  ts: string
  ref: string
  unit: string | null
  value: unknown
  source: string
  details: Record<string, unknown>
  event_id: number
  record_id: number
  event_type: string
}

export interface AlertEvidence {
  /** Seen in the Phase 2 sample ("manual"); absent from older samples. */
  source?: string
  facts: Record<string, unknown>
  events: AlertEvent[]
  thresholds: Record<string, number>
  event_count: number
}

export type RawAlert = Omit<Item, 'first_ts' | 'last_ts' | 'detected_ts' | 'incident_id' | 'severity' | 'status' | 'title'> & {
  /** OpenAPI: string | null (every sample has a string). */
  title: string | null
  severity: string
  status: string
  first_ts: string
  last_ts: string
  detected_ts: string
  incident_id: number | null
}

export type RawAlertDetail = RawAlert & {
  evidence: AlertEvidence | null
  /** Defensive: backend sends a structured object; older rows may hold a string. */
  explanation: string | Record<string, unknown> | null
  explanation_source: string | null
}
