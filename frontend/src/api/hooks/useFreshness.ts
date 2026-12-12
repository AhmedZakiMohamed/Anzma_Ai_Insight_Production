import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { USE_MOCKS } from '@/mocks'
import { mockDataGaps, mockFreshness, mockLiveness } from '@/mocks/freshness'
import type { RawDataGaps } from '../models/data_gaps'
import type { RawFreshness } from '../models/freshness'
import type { RawLiveness } from '../models/liveness'
import { request } from '../client'
import { keys } from '../keys'
import {
  dataGapFiltersToQuery, freshnessFiltersToQuery, livenessFiltersToQuery, normalizeDataGaps, normalizeFreshness,
  normalizeLiveness, type DataGapFilters, type FreshnessFilters, type LivenessFilters,
} from '../normalize'

/** GET /api/v1/freshness. Server paging; permission sources.view. */
export function useFreshness(filters: FreshnessFilters, enabled = true) {
  return useQuery({
    queryKey: keys.freshness.list(filters),
    queryFn: async () =>
      normalizeFreshness(
        USE_MOCKS ? await mockFreshness(filters) : await request<RawFreshness>('/api/v1/freshness', { query: freshnessFiltersToQuery(filters) }),
      ),
    placeholderData: keepPreviousData,
    enabled,
  })
}

/** GET /api/v1/data-gaps. Server paging; permission sources.view. */
export function useDataGaps(filters: DataGapFilters, enabled = true) {
  return useQuery({
    queryKey: keys.freshness.gaps(filters),
    queryFn: async () =>
      normalizeDataGaps(
        USE_MOCKS ? await mockDataGaps(filters) : await request<RawDataGaps>('/api/v1/data-gaps', { query: dataGapFiltersToQuery(filters) }),
      ),
    placeholderData: keepPreviousData,
    enabled,
  })
}

/** GET /api/v1/sources/liveness. Envelope only: the per-item shape is unknown (docs/draft-shapes.md). */
export function useSourceLiveness(filters: LivenessFilters, enabled = true) {
  return useQuery({
    queryKey: keys.freshness.liveness(filters),
    queryFn: async () =>
      normalizeLiveness(
        USE_MOCKS
          ? await mockLiveness(filters)
          : await request<RawLiveness>('/api/v1/sources/liveness', { query: livenessFiltersToQuery(filters) }),
      ),
    placeholderData: keepPreviousData,
    enabled,
  })
}
