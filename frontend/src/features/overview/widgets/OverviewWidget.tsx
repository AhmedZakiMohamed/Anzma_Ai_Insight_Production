import { useOverview } from '@/api/hooks/useDashboard'
import { ErrorState } from '@/components/states'
import { EmbeddedPanelContext } from '@/components/data/panelContext'
import { IncidentsPanel, KeyFiguresPanel } from '../OverviewPanels'
import { hardFailed } from '../panelState'
import type { WidgetProps } from '../widgets'

/** Key figures and incidents by asset. System health is the full-width band above the grid (see DashboardGrid). */
export function OverviewWidget({ filters }: WidgetProps) {
  const q = useOverview(filters)
  if (hardFailed(q)) return <ErrorState bare error={q.error} onRetry={() => void q.refetch()} />
  return (
    <EmbeddedPanelContext.Provider value>
      <div className="space-y-4">
        <KeyFiguresPanel query={q} />
        <IncidentsPanel query={q} />
      </div>
    </EmbeddedPanelContext.Provider>
  )
}
