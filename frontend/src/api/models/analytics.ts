// POST /api/v1/analytics/execute. Request is confirmed (contract + OpenAPI AnalyticsRequest).
// The response shape is UNKNOWN: no sample exists, so it is typed `unknown` and never assumed.
// `after_local` (HH:MM:SS, backend default 20:00:00) is not sent: which analysis it applies to is unconfirmed.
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

// ---- DRAFT, UNVERIFIED, MOCK-ONLY (docs/draft-shapes.md "Analytics result") ----
// Not the backend response. Produced only by src/mocks/analytics.ts; replace with the real shape once a sample exists.
export type DraftColumnType = 'string' | 'number' | 'datetime'
export interface RawDraftAnalyticsResult {
  columns: { key: string; label: string; type: DraftColumnType }[]
  rows: Record<string, string | number | null>[]
  /** ISO 8601 UTC */
  as_of: string
  result_id?: string | null
  calculation_version?: string | null
  limitations?: string[] | null
  data_gaps?: string[] | null
}
