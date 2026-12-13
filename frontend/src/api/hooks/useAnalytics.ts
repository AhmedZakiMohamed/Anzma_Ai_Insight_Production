import { useMutation } from '@tanstack/react-query'
import { isMock } from '@/mocks/mode'
import { mockAnalyticsExecute } from '@/mocks/analytics'
import { request } from '../client'
import { analyticsToBody, normalizeAnalyticsResult, type AnalyticsRun } from '../normalize'

/**
 * POST /api/v1/analytics/execute. `raw` is the untouched response (kept for "Technical details"). `result` is the normalized,
 * sample-verified envelope, or null when the response is not an analytics envelope (the screen then shows the raw data, export off).
 */
export function useRunAnalysis() {
  return useMutation({
    mutationFn: async (run: AnalyticsRun) => {
      const body = analyticsToBody(run)
      const mock = isMock('analytics')
      const raw = mock ? await mockAnalyticsExecute(body) : await request<unknown>('/api/v1/analytics/execute', { method: 'POST', body })
      return { raw, result: normalizeAnalyticsResult(raw), isMock: mock, run }
    },
  })
}
