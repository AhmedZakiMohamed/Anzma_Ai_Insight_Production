import { useCallback, useMemo } from 'react'
import { useSearchParams } from 'react-router'
import { ANALYSIS_TYPES, type AnalysisType } from '@/api/models/analytics'

export interface ReportDraft { analysis?: AnalysisType; start: string; end: string; after: string }

export const DEFAULT_AFTER = '20:00'

const DATE = /^\d{4}-\d{2}-\d{2}$/
const TIME = /^([01]\d|2[0-3]):[0-5]\d(:[0-5]\d)?$/

/** Report inputs live in the URL (analysis, from, to) next to the global building filter. */
export function useAnalyticsParams() {
  const [params, setParams] = useSearchParams()
  const sp = params.toString()
  const draft = useMemo<ReportDraft>(() => {
    const p = new URLSearchParams(sp)
    const from = p.get('from') ?? ''
    const to = p.get('to') ?? ''
    const after = p.get('after')
    return {
      analysis: ANALYSIS_TYPES.find((a) => a === p.get('analysis')),
      start: DATE.test(from) ? from : '',
      end: DATE.test(to) ? to : '',
      after: after !== null && TIME.test(after) ? after.slice(0, 5) : after === '' ? '' : DEFAULT_AFTER,
    }
  }, [sp])
  const update = useCallback(
    (patch: Partial<ReportDraft>) =>
      setParams((prev) => {
        const next = new URLSearchParams(prev)
        const set = (k: string, v?: string) => (v ? next.set(k, v) : next.delete(k))
        if ('analysis' in patch) set('analysis', patch.analysis)
        if ('start' in patch) set('from', patch.start)
        if ('end' in patch) set('to', patch.end)
        if ('after' in patch) next.set('after', patch.after ?? '')
        return next
      }, { replace: true }),
    [setParams],
  )
  return { draft, update }
}

export type ReportErrors = Partial<Record<'analysis' | 'start' | 'end' | 'after', 'analytics.err.analysis' | 'analytics.err.start' | 'analytics.err.end' | 'analytics.err.range' | 'analytics.err.after'>>

/** ISO dates compare lexically. */
export function validateReport(d: ReportDraft): ReportErrors {
  const e: ReportErrors = {}
  if (!d.analysis) e.analysis = 'analytics.err.analysis'
  if (!d.start) e.start = 'analytics.err.start'
  if (!d.end) e.end = 'analytics.err.end'
  if (d.start && d.end && d.end < d.start) e.end = 'analytics.err.range'
  if (d.analysis === 'doors.after_hours' && !TIME.test(d.after)) e.after = 'analytics.err.after'
  return e
}
