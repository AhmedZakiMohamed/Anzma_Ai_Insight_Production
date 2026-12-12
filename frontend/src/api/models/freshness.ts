// Raw shape of GET /api/v1/freshness (from contract/samples/freshness.json).
export type RawFreshnessState = 'FRESH' | 'MISSING' | 'STALE' | 'UNKNOWN'
export type RawRecordKind = 'event' | 'telemetry'

export interface RawOpenGap {
  gap_start: string
  detected_at: string
  expected_interval_seconds: number
  opened_in_work_hours: boolean
  cause: string
}

export interface RawFreshnessItem {
  building_code: string
  source_code: string | null
  asset_code: string
  record_kind: RawRecordKind
  metric_code: string | null
  event_type: string | null
  freshness: RawFreshnessState
  last_observed_at: string
  last_received_at: string | null
  age_seconds: number
  expected_interval_seconds: number
  evaluated_at: string
  open_gap: RawOpenGap | null
}

export interface RawFreshness {
  evaluated_at: string
  evaluation_age_seconds: number
  snapshot_stale: boolean
  state_counts: Record<RawFreshnessState, number>
  limit: number
  offset: number
  total: number
  next_offset: number | null
  items: RawFreshnessItem[]
}
