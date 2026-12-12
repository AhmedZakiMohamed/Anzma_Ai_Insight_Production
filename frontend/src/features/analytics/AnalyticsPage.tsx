import { FileBarChart } from 'lucide-react'
import { isForbidden } from '@/api/errors'
import { useDashboardFilters } from '@/api/hooks/useDashboard'
import { useRunAnalysis } from '@/api/hooks/useAnalytics'
import type { AnalyticsRun } from '@/api/normalize'
import { useDashboardParams } from '@/components/filters/useDashboardParams'
import { EmptyState, ErrorState, ForbiddenState } from '@/components/states'
import { ExportMenu } from '@/components/export/ExportMenu'
import { AsOfStamp } from '@/components/ui/AsOfStamp'
import { PageHeader } from '@/components/ui/PageHeader'
import { SafeValue } from '@/components/ui/SafeValue'
import { Skeleton } from '@/components/ui/skeleton'
import { buildAnalyticsExport, MAX_EXPORT_ROWS } from '@/lib/export'
import { formatNumber } from '@/lib/format'
import { t, tf, type MessageKey } from '@/lib/i18n'
import { ResultTable } from './ResultTable'
import { ReportForm } from './ReportForm'
import { useAnalyticsParams, type ReportDraft } from './useAnalyticsParams'

const DISPLAY_LIMIT = 200

export function AnalyticsPage() {
  const { draft, update } = useAnalyticsParams()
  const { filters } = useDashboardParams()
  const options = useDashboardFilters()
  const run = useRunAnalysis()
  const buildingName = filters.building
    ? (options.data?.buildings.find((b) => b.code === filters.building)?.name ?? filters.building)
    : undefined

  const result = run.isPending || run.isError ? undefined : run.data?.result
  const getDocument = () => {
    const data = run.data
    if (!data?.result) throw new Error(t('export.noResult'))
    const label = data.run.building ? (buildingName ?? data.run.building) : t('analytics.form.building.all')
    return buildAnalyticsExport(data.result, data.run, label)
  }

  const start = (d: ReportDraft) => {
    if (run.isPending || !d.analysis) return
    run.mutate({ analysis: d.analysis, startDate: d.start, endDate: d.end, building: filters.building })
  }
  const retry = () => run.variables && !run.isPending && run.mutate(run.variables as AnalyticsRun)

  return (
    <div className="space-y-4">
      <PageHeader title={t('analytics.title')} subtitle={t('analytics.subtitle')} />
      <div className="grid items-start gap-4 lg:grid-cols-[22rem_minmax(0,1fr)]">
        <section aria-label={t('analytics.form.title')} className="rounded-lg border border-border bg-surface p-4">
          <h2 className="mb-3 text-base font-semibold">{t('analytics.form.title')}</h2>
          <ReportForm draft={draft} buildingName={buildingName} pending={run.isPending} onChange={update} onRun={start} />
        </section>

        <section aria-label={t('analytics.results.title')} aria-live="polite" className="min-w-0 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-base font-semibold">{t('analytics.results.title')}</h2>
            <div className="flex items-center gap-3">
              {result && <AsOfStamp iso={result.asOf} />}
              {/* TODO(permissions): pass canExport once /auth/me exposes "reports.export". */}
              <ExportMenu rowCount={result?.rows.length} getDocument={getDocument} />
            </div>
          </div>
          {run.isPending ? (
            <div role="status" aria-busy="true" aria-label={t('analytics.results.loading')}>
              <Skeleton className="h-40 w-full" />
            </div>
          ) : run.isError ? (
            isForbidden(run.error) ? <ForbiddenState message={run.error.message} /> : <ErrorState error={run.error} onRetry={retry} />
          ) : run.data ? (
            <div className="space-y-3 rounded-lg border border-border bg-surface p-4">
              <p className="text-sm text-muted">
                {tf('analytics.results.scope', {
                  analysis: t(`analytics.analysis.${run.data.run.analysis}` as MessageKey),
                  start: run.data.run.startDate,
                  end: run.data.run.endDate,
                  building: run.data.run.building ? (buildingName ?? run.data.run.building) : t('analytics.form.building.all'),
                })}
              </p>
              {run.data.result ? (
                <>
                  <ResultTable result={run.data.result} limit={DISPLAY_LIMIT} />
                  {run.data.result.rows.length > DISPLAY_LIMIT && (
                    <p className="text-xs text-muted">
                      {tf('analytics.results.table.shown', {
                        shown: formatNumber(DISPLAY_LIMIT), total: formatNumber(run.data.result.rows.length), max: formatNumber(MAX_EXPORT_ROWS),
                      })}
                    </p>
                  )}
                  {([['analytics.results.limitations', run.data.result.limitations], ['analytics.results.gaps', run.data.result.dataGaps]] as const).map(([k, items]) =>
                    items.length ? (
                      <div key={k}>
                        <h3 className="text-sm font-semibold">{t(k)}</h3>
                        <ul className="ms-4 list-disc text-sm">{items.map((x, i) => <li key={i}>{x}</li>)}</ul>
                      </div>
                    ) : null,
                  )}
                </>
              ) : run.data.isMock ? (
                <>
                  <h3 className="text-sm font-semibold">{t('analytics.results.pending.title')}</h3>
                  <p className="max-w-prose text-sm">{t('analytics.results.pending.body')}</p>
                </>
              ) : (
                <>
                  <h3 className="text-sm font-semibold">{t('analytics.results.raw.title')}</h3>
                  <p className="max-w-prose text-sm">{t('analytics.results.raw.body')}</p>
                  {run.data.raw == null ? <p className="text-sm text-muted">{t('analytics.results.raw.empty')}</p> : <SafeValue value={run.data.raw} />}
                </>
              )}
            </div>
          ) : (
            <EmptyState icon={FileBarChart} title={t('analytics.results.empty.title')} body={t('analytics.results.empty.body')} />
          )}
        </section>
      </div>
    </div>
  )
}
