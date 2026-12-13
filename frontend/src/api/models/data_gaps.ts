// Raw shape of GET /api/v1/data-gaps (from contract/samples/data_gaps.json).
import type { RawRecordKind } from './freshness'

export interface RawCauseChange {
  old_cause: string | null
  new_cause: string
  changed_at: string
}

export interface RawDataGap {
  building_code: string
  source_code: string | null
  asset_code: string
  record_kind: RawRecordKind
  metric_code: string | null
  event_type: string | null
  gap_start: string
  gap_end: string | null
  detected_at: string
  expected_interval_seconds: number
  opened_in_work_hours: boolean
  cause: string
  cause_updated_at: string
  closed_by: string | null
  closed_at: string | null
  last_evaluated_at: string
  /** Empty in every sample; item shape from OpenAPI. */
  cause_history: RawCauseChange[]
}

export interface RawDataGaps {
  status: string
  limit: number
  offset: number
  total: number
  next_offset: number | null
  items: RawDataGap[]
}
