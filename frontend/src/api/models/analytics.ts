// POST /api/v1/analytics/execute. Request: OpenAPI AnalyticsRequest. Response: sample-verified envelope (RawAnalyticsResult, below).
// `after_local` (HH:MM:SS, backend default 20:00:00) applies to doors.after_hours only; it is sent for that analysis alone.
export const ANALYSIS_TYPES = ['doors.after_hours', 'devices.offline_frequency'] as const
export type AnalysisType = (typeof ANALYSIS_TYPES)[number]

export interface RawAnalyticsRequest {
  analysis: AnalysisType
  /** YYYY-MM-DD */
  start_date: string
  /** YYYY-MM-DD */
  end_date: string
  building_code?: string
  after_local?: string
}

export interface RawAnalyticsColumn { key: string; type: string }

/**
 * Response envelope, verified against the real samples (docs/contract-refresh.md "Analytics sample-verified drift").
 * Everything is optional-tolerant: unknown extra keys exist (canonical_*, limitation_codes, limitation_details, data_as_of,
 * source_ids) and are ignored. `complete` was null in every sample; `completeness` and `status` are strings.
 */
export interface RawAnalyticsResult {
  result_id: string
  tool: string
  parameters: {
    start_date: string
    end_date: string
    building_code: string | null
    /** doors.after_hours only. Echoed as sent: the Phase 2 sample shows "20:00" (HH:MM), so do not assume HH:MM:SS. */
    after_local?: string
    /** devices.offline_frequency only, DB system codes */
    systems?: string[]
  }
  /** ISO 8601 with fractional seconds */
  generated_at: string
  trace_id: string
  query_version: string
  /** Samples: PARTIAL */
  status?: string
  /** Samples: SOURCE_RECORDS. OpenAPI: string | null. */
  quality?: string | null
  /** Samples: null. Never read as "everything was checked". */
  complete?: boolean | null
  /** Samples: UNKNOWN */
  completeness?: string
  truncated: boolean
  columns: RawAnalyticsColumn[]
  rows: Record<string, unknown>[]
  total_rows: number
  limitations: string[]
  [extra: string]: unknown
}

/** evidence_refs items (devices.offline_frequency sample); extra keys exist and are ignored. */
export interface RawEvidenceRef { event_id?: string | number; source_event_id?: string | number; source_code?: string }
