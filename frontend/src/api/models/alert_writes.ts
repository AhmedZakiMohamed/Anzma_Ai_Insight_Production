// Raw shapes of POST /alerts/run and POST /alerts/{id}/explain (OpenAPI AlertDetectResponse, AlertExplainResponse).
export interface RawDetectResult {
  as_of: string | null
  window: { from: string; to: string } | null
  detected: number
  new_alerts: number
  incidents_created: number
  alerts_attached: number
  limitations: string[]
}

export interface RawExplainResult {
  answer: string
  language: string
  tool_used: string
  model_used: string | null
  /** llm = local model answered; fallback = model unavailable or rejected, built from stored evidence; rules = nothing explained. */
  ai_source: string
  data_sufficiency: string
  window: Record<string, unknown> | null
  evidence: Record<string, unknown>[]
  references: { assets: number[]; incidents: number[] }
  validation: { status: string; scope: string; checks_run: string[]; errors: string[]; attempts: number }
  limitations: string[]
  recommendations: Record<string, unknown>[]
  probable_causes: Record<string, unknown>[]
  evidence_verification: { checked: number; verified: number; unverified: number; problems: { alert_id: number; ref: string; problem: string }[] } | null
}
