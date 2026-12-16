import { FileBarChart, SearchX } from 'lucide-react'
import { ApiError, isApiError, isForbidden } from '@/api/errors'
import { useDashboardFilters } from '@/api/hooks/useDashboard'
import { useRunAnalysis } from '@/api/hooks/useAnalytics'
import type { AnalyticsRun } from '@/api/normalize'
import { useDashboardParams } from '@/components/filters/useDashboardParams'
import { EmptyState, ErrorState, ForbiddenState } from '@/components/states'
import { PageHeader } from '@/components/ui/PageHeader'
import { SafeValue } from '@/components/ui/SafeValue'
import { Skeleton } from '@/components/ui/skeleton'
import { formatNumber } from '@/lib/format'
import { t, tf, type MessageKey } from '@/lib/i18n'
import { ExportCsvButton } from './ExportCsvButton'
import { LimitationNotes, QualityIndicator, ResultSummary, TruncatedNotice } from './ResultSummary'
import { ReportForm } from './ReportForm'
import { ResultTable } from './ResultTable'
import { TechnicalDetails } from './TechnicalDetails'
import { useAnalyticsParams, type ReportDraft } from './useAnalyticsParams'

/** 4xx from the server in readable copy: the parsed message when it is plain text, never a JSON blob. */
function readable(e: unknown): unknown {
  if (!isApiError(e) || e.status < 400 || e.status >= 500 || e.status === 401 || e.status === 403) return e
  const plain = e.message && !/^\s*[{[]/.test(e.message)
  return new ApiError(e.status, e.code, plain ? tf('analytics.err.server', { message: e.message }) : t('analytics.err.server.generic'), e.retryAfter)
}

export function AnalyticsPage() {
  const { draft, update } = useAnalyticsParams()
  const { filters } = useDashboardParams()
  const options = useDashboardFilters()
  const run = useRunAnalysis()
  const buildingName = filters.building
    ? (options.data?.buildings.find((b) => b.code === filters.building)?.name ?? filters.building)
    : undefined

  const data = run.isPending || run.isError ? undefined : run.data
  const result = data?.result ?? null

  const start = (d: ReportDraft) => {
    if (run.isPending || !d.analysis) return
    run.mutate({ analysis: d.analysis, startDate: d.start, endDate: d.end, building: filters.building, after: d.after })
  }
  const retry = () => run.variables && !run.isPending && run.mutate(run.variables as AnalyticsRun)
  const count = result ? result.rows.length : 0

  return (
    <div className="space-y-4">
      <PageHeader title={t('analytics.title')} subtitle={t('analytics.subtitle')} mockModule="analytics" />
      <div className="grid items-start gap-4 lg:grid-cols-[22rem_minmax(0,1fr)]">
        <section aria-label={t('analytics.form.title')} className="rounded-lg border border-border bg-surface p-4">
          <h2 className="mb-3 text-base font-semibold">{t('analytics.form.title')}</h2>
          <ReportForm draft={draft} buildingName={buildingName} pending={run.isPending} onChange={update} onRun={start} />
        </section>

        <section aria-label={t('analytics.results.title')} className="min-w-0 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-base font-semibold">{t('analytics.results.title')}</h2>
            {/* TODO(permissions): /auth/me exposes permissions now; pass canExport from usePermissions for "reports.export" (not wired yet). */}
            <ExportCsvButton result={result} />
          </div>
          <p role="status" className="sr-only">
            {result ? (count === 0 ? t('analytics.count.none') : count === 1 ? t('analytics.count.rows.one') : tf('analytics.count.rows', { count: formatNumber(count) })) : ''}
          </p>
          {run.isPending ? (
            <div role="status" aria-busy="true" aria-label={t('analytics.results.loading')}>
              <Skeleton className="h-40 w-full" />
            </div>
          ) : run.isError ? (
            isForbidden(run.error) ? <ForbiddenState message={run.error.message} /> : <ErrorState error={readable(run.error)} onRetry={retry} />
          ) : data ? (
            result ? (
              <div className="space-y-3 rounded-lg border border-border bg-surface p-4">
                <ResultSummary result={result} buildingName={buildingName} />
                <QualityIndicator result={result} />
                {result.truncated && <TruncatedNotice result={result} />}
                {result.rows.length === 0 ? (
                  <EmptyState bare icon={SearchX} title={t('analytics.empty.title')} body={t('analytics.empty.body')} />
                ) : (
                  <ResultTable
                    result={result}
                    caption={`${t('analytics.results.table.label')}: ${result.analysis ? t(`analytics.analysis.${result.analysis}` as MessageKey) : result.tool}`}
                  />
                )}
                <LimitationNotes items={result.limitations} />
                <TechnicalDetails result={result} raw={data.raw} />
              </div>
            ) : (
              <div className="space-y-3 rounded-lg border border-border bg-surface p-4">
                <h3 className="text-sm font-semibold">{t('analytics.results.raw.title')}</h3>
                <p className="max-w-prose text-sm">{t('analytics.results.raw.body')}</p>
                {data.raw == null ? <p className="text-sm text-muted">{t('analytics.results.raw.empty')}</p> : <SafeValue value={data.raw} />}
              </div>
            )
          ) : (
            <EmptyState icon={FileBarChart} title={t('analytics.results.empty.title')} body={t('analytics.results.empty.body')} />
          )}
        </section>
      </div>
    </div>
  )
}
