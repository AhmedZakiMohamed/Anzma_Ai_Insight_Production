// Raw shape of GET /api/v1/sources/liveness. Source of truth: contract/openapi.json (LivenessResponse / LivenessItemResponse).
// The real sample (contract/samples/real/sources_liveness.json) has items: [], so the item shape is NOT from a sample.
export interface RawLivenessItem {
  building_code: string
  source_code: string
  /** Free string in the schema; the set of values is not documented. */
  state: string
  reason_code: string | null
  reason_message: string | null
  evaluated_at: string
  last_received_at: string | null
  age_seconds: number | null
  expected_interval_seconds: number | null
  active_series_count: number
  stale_series_count: number
  missing_series_count: number
  mass_stale: boolean
  last_success_at: string | null
  last_error_at: string | null
  last_error: string | null
  last_error_truncated: boolean
  /** Connector diagnostics: any JSON value (normally an object), null when absent or unreadable. Render only through SafeValue. */
  connector_status: unknown
  /** True when connector_status was dropped (unreadable or over 8 KiB). */
  connector_status_omitted: boolean
}

export interface RawLiveness {
  /** null when no evaluation exists yet. */
  evaluated_at: string | null
  evaluation_age_seconds: number | null
  snapshot_stale: boolean
  limit: number
  offset: number
  total: number
  next_offset: number | null
  items: RawLivenessItem[]
}
