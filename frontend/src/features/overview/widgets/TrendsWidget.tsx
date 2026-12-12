import { useTrends } from '@/api/hooks/useDashboard'
import { EmbeddedPanelContext } from '@/components/data/panelContext'
import { ErrorState } from '@/components/states'
import { hardFailed } from '../panelState'
import { TopAssetsPanel, TrendCharts } from '../TrendsSection'
import type { WidgetProps } from '../widgets'

/** Everything the old Overview drew from /dashboard/trends: top assets and the four charts. */
export function TrendsWidget({ filters }: WidgetProps) {
  const q = useTrends(filters)
  if (hardFailed(q)) return <ErrorState bare error={q.error} onRetry={() => void q.refetch()} />
  return (
    <EmbeddedPanelContext.Provider value>
      <div className="space-y-4">
        <TopAssetsPanel query={q} />
        <TrendCharts query={q} />
      </div>
    </EmbeddedPanelContext.Provider>
  )
}
