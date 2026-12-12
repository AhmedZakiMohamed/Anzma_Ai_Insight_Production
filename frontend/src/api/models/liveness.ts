// Raw shape of GET /api/v1/sources/liveness (contract/samples/liveness.json). The sample has no items: per-item shape UNKNOWN.
export interface RawLiveness {
  evaluated_at: string
  evaluation_age_seconds: number
  snapshot_stale: boolean
  limit: number
  offset: number
  total: number
  next_offset: number | null
  items: unknown[]
}
