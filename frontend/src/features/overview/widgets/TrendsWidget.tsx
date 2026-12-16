import { useTrends } from '@/api/hooks/useDashboard'
import { EmbeddedPanelContext } from '@/components/data/panelContext'
import { hardFailed } from '../panelState'
import { QueryError } from '../QueryError'
import { TopAssetsPanel, TrendCharts } from '../TrendsSection'
import type { WidgetProps } from '../widgets'

/** Everything the old Overview drew from /dashboard/trends: top assets and the four charts. */
export function TrendsWidget({ filters }: WidgetProps) {
  const q = useTrends(filters)
  if (hardFailed(q)) return <QueryError bare error={q.error} onRetry={() => void q.refetch()} />
  return (
    <EmbeddedPanelContext.Provider value>
      <div className="space-y-4">
        <TopAssetsPanel query={q} />
        <TrendCharts query={q} />
      </div>
    </EmbeddedPanelContext.Provider>
  )
}
