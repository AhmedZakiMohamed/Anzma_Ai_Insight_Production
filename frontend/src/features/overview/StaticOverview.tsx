import { useOverview, useTrends } from '@/api/hooks/useDashboard'
import { useDashboardParams } from '@/components/filters/useDashboardParams'
import { ErrorState } from '@/components/states'
import { HealthPanel, IncidentsPanel, KeyFiguresPanel } from './OverviewPanels'
import { hardFailed } from './panelState'
import { TopAssetsPanel, TrendCharts } from './TrendsSection'

/** The fixed Overview layout. Fallback whenever the saved layout cannot be loaded. */
export function StaticOverview() {
  const { filters } = useDashboardParams()
  const overview = useOverview(filters)
  const trends = useTrends(filters)
  const overviewFailed = hardFailed(overview)
  const trendsFailed = hardFailed(trends)

  return (
    <div className="space-y-4">
      {overviewFailed && <ErrorState error={overview.error} onRetry={() => void overview.refetch()} />}
      {!overviewFailed && (
        <>
          <HealthPanel query={overview} />
          <KeyFiguresPanel query={overview} />
        </>
      )}

      <div className="grid gap-4 xl:grid-cols-3">
        {!overviewFailed && (
          <IncidentsPanel query={overview} className={trendsFailed ? 'xl:col-span-3' : 'xl:col-span-2'} />
        )}
        {!trendsFailed && <TopAssetsPanel query={trends} className={overviewFailed ? 'xl:col-span-3' : undefined} />}
      </div>

      {trendsFailed ? (
        <ErrorState error={trends.error} onRetry={() => void trends.refetch()} />
      ) : (
        <TrendCharts query={trends} />
      )}
    </div>
  )
}
