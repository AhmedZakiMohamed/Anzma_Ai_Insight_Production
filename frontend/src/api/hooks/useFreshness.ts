import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { mockDataGaps, mockFreshness, mockLiveness } from '@/mocks/freshness'
import { isMock } from '@/mocks/mode'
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
  const mock = isMock('freshness')
  return useQuery({
    queryKey: keys.freshness.list(filters, mock),
    queryFn: async () =>
      normalizeFreshness(
        mock ? await mockFreshness(filters) : await request<RawFreshness>('/api/v1/freshness', { query: freshnessFiltersToQuery(filters) }),
      ),
    placeholderData: keepPreviousData,
    enabled,
  })
}

/** GET /api/v1/data-gaps. Server paging; permission sources.view. */
export function useDataGaps(filters: DataGapFilters, enabled = true) {
  const mock = isMock('freshness')
  return useQuery({
    queryKey: keys.freshness.gaps(filters, mock),
    queryFn: async () =>
      normalizeDataGaps(
        mock ? await mockDataGaps(filters) : await request<RawDataGaps>('/api/v1/data-gaps', { query: dataGapFiltersToQuery(filters) }),
      ),
    placeholderData: keepPreviousData,
    enabled,
  })
}

/** GET /api/v1/sources/liveness. Items stay as the service sent them: the item shape has never been sampled. */
export function useSourceLiveness(filters: LivenessFilters, enabled = true) {
  const mock = isMock('freshness')
  return useQuery({
    queryKey: keys.freshness.liveness(filters, mock),
    queryFn: async () =>
      normalizeLiveness(
        mock
          ? await mockLiveness(filters)
          : await request<RawLiveness>('/api/v1/sources/liveness', { query: livenessFiltersToQuery(filters) }),
      ),
    placeholderData: keepPreviousData,
    enabled,
  })
}
