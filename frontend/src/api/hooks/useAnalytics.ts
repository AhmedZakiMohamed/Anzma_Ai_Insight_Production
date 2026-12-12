import { useMutation } from '@tanstack/react-query'
import { USE_MOCKS } from '@/mocks'
import { mockAnalyticsExecute } from '@/mocks/analytics'
import { request } from '../client'
import { analyticsToBody, normalizeDraftAnalyticsResult, type AnalyticsRun } from '../normalize'

/**
 * POST /api/v1/analytics/execute. `raw` is the untouched response (real shape unverified). `result` is the normalized DRAFT shape
 * and exists in mock mode only; against the real backend it stays `undefined` until a sample is verified. Errors are shown by the screen.
 */
export function useRunAnalysis() {
  return useMutation({
    mutationFn: async (run: AnalyticsRun) => {
      const body = analyticsToBody(run)
      if (USE_MOCKS) {
        const draft = await mockAnalyticsExecute(body)
        return { raw: undefined as unknown, result: normalizeDraftAnalyticsResult(draft), isMock: true, run }
      }
      const raw = await request<unknown>('/api/v1/analytics/execute', { method: 'POST', body })
      return { raw, result: undefined, isMock: false, run }
    },
  })
}
