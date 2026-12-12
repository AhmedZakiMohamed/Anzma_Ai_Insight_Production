import { useLayout, useWidgetCatalog } from '@/api/hooks/useDashboardBuilder'
import { CustomizeButton } from '@/components/dashboard/CustomizeButton'
import { DashboardGridSkeleton } from '@/components/dashboard/DashboardGridSkeleton'
import { useDashboardParams } from '@/components/filters/useDashboardParams'
import { EmptyState } from '@/components/states'
import { Button } from '@/components/ui/button'
import { t } from '@/lib/i18n'
import { CustomizeMode } from './CustomizeMode'
import { ActiveScope } from './ActiveScope'
import { DashboardGrid } from './DashboardGrid'
import { OverviewHeader } from './OverviewHeader'
import { StaticOverview } from './StaticOverview'
import { useCustomizeParam } from './useCustomizeParam'

function EmptyLayout({ onCustomize }: { onCustomize: () => void }) {
  const catalog = useWidgetCatalog()
  const none = catalog.data?.length === 0
  return (
    <div className="rounded-lg border border-border bg-surface">
      <EmptyState
        title={none ? t('builder.noneAvailable.title') : t('builder.empty.title')}
        body={none ? t('builder.noneAvailable.body') : t('builder.empty.body')}
        action={none ? undefined : <CustomizeButton onClick={onCustomize} />}
      />
    </div>
  )
}

export function OverviewPage() {
  const { filters } = useDashboardParams()
  const layout = useLayout()
  const [customize, setCustomize] = useCustomizeParam()
  const data = layout.data
  // Never a broken page: if the layout cannot be loaded (error, forbidden, endpoint missing) the fixed overview takes over.
  const fallback = layout.isError && !data

  if (customize && data) {
    return <CustomizeMode layout={data.layout} source={data.source} global={filters} onExit={() => setCustomize(false)} />
  }

  return (
    <div className="space-y-4">
      <OverviewHeader
        source={data?.source}
        actions={<CustomizeButton onClick={() => setCustomize(true)} disabledReason={data ? undefined : t('builder.customize.unavailable')} />}
      />
      <ActiveScope />
      {fallback && (
        <div role="status" className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-border bg-surface-2 px-3 py-2 text-sm text-muted">
          <span>{t('builder.fallback')}</span>
          <Button variant="outline" size="sm" onClick={() => void layout.refetch()}>{t('state.retry')}</Button>
        </div>
      )}
      {layout.isPending ? <DashboardGridSkeleton />
        : !data ? <StaticOverview />
        : data.layout.widgets.length === 0 ? <EmptyLayout onCustomize={() => setCustomize(true)} />
        : <DashboardGrid layout={data.layout} global={filters} />}
    </div>
  )
}
