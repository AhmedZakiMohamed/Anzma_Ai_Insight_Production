import { useEffect, useRef } from 'react'
import { Link, useParams } from 'react-router'
import { useLayout, useWidgetCatalog } from '@/api/hooks/useDashboardBuilder'
import { useDashboard, useDashboards } from '@/api/hooks/useDashboards'
import { isApiError } from '@/api/errors'
import type { LayoutResult } from '@/api/normalize'
import { CustomizeButton } from '@/components/dashboard/CustomizeButton'
import { DashboardGridSkeleton } from '@/components/dashboard/DashboardGridSkeleton'
import { DashboardSwitcher } from '@/components/dashboard/DashboardSwitcher'
import { useDashboardParams } from '@/components/filters/useDashboardParams'
import { EmptyState } from '@/components/states'
import { Button } from '@/components/ui/button'
import { t } from '@/lib/i18n'
import { CustomizeMode } from './CustomizeMode'
import { ActiveScope } from './ActiveScope'
import { DashboardGrid } from './DashboardGrid'
import { OverviewHeader } from './OverviewHeader'
import { QueryError } from './QueryError'
import { StaticOverview } from './StaticOverview'
import { useApplySavedFilters } from './savedFilters'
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

/**
 * `/` is the default dashboard (served by the original single-layout routes, so it also works for users who have none yet:
 * they see the role default). `/dashboards/:id` is one of the user's own dashboards. Each keeps its own layout.
 */
export function OverviewPage() {
  const { id: idParam } = useParams()
  const dashboardId = idParam === undefined ? undefined : /^[1-9]\d{0,15}$/.test(idParam) ? Number(idParam) : null
  const byId = dashboardId !== undefined
  const { filters } = useDashboardParams()
  const legacy = useLayout(!byId)
  const detail = useDashboard(typeof dashboardId === 'number' ? dashboardId : undefined)
  const list = useDashboards()
  const [customize, setCustomize] = useCustomizeParam()
  const applySaved = useApplySavedFilters()

  const query = byId ? detail : legacy
  const data: LayoutResult | undefined = byId ? (detail.data && { layout: detail.data.layout, source: 'custom' }) : legacy.data
  const currentId = byId ? (typeof dashboardId === 'number' ? dashboardId : null) : list.data?.defaultId ?? null
  const title = list.data?.dashboards.find((d) => d.id === currentId)?.name

  // Opening a dashboard starts from its saved filters for whatever the address does not set (once per dashboard per visit).
  const seededFor = useRef<string | null>(null)
  const openKey = byId ? `id:${currentId}` : 'home'
  const opened = data?.layout
  useEffect(() => {
    if (!opened || seededFor.current === openKey) return
    seededFor.current = openKey
    applySaved(opened.filters, 'missing')
  }, [opened, openKey, applySaved])
  const switcher = list.data && <DashboardSwitcher list={list.data} currentId={currentId} />

  if (byId && (dashboardId === null || (detail.isError && isApiError(detail.error) && detail.error.status === 404))) {
    return (
      <div className="space-y-4">
        <div className="rounded-lg border border-border bg-surface">
          <EmptyState title={t('dashboards.notFound.title')} body={t('dashboards.notFound.body')}
            action={<Button asChild variant="outline" size="sm"><Link to="/dashboards">{t('dashboards.manage')}</Link></Button>} />
        </div>
      </div>
    )
  }
  // A dashboard that cannot be loaded says so with Retry. Only the default view falls back to the fixed overview (never a broken home page).
  if (byId && detail.isError && !detail.data) return <QueryError error={detail.error} onRetry={() => void detail.refetch()} />
  const fallback = !byId && legacy.isError && !data

  if (customize && data) {
    return <CustomizeMode layout={data.layout} source={data.source} global={filters} onExit={() => setCustomize(false)}
      dashboardId={byId ? currentId ?? undefined : undefined} title={title} extra={switcher}
      onFiltersSaved={(saved) => applySaved(saved, 'all', true)} />
  }

  return (
    <div className="space-y-4">
      <OverviewHeader
        source={data?.source}
        title={title}
        extra={switcher}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Button asChild variant="outline" size="sm"><Link to="/dashboards">{t('dashboards.manage')}</Link></Button>
            <CustomizeButton onClick={() => setCustomize(true)} disabledReason={data ? undefined : t('builder.customize.unavailable')} />
          </div>
        }
      />
      <ActiveScope />
      {fallback && (
        <div role="status" className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-border bg-surface-2 px-3 py-2 text-sm text-muted">
          <span>{t('builder.fallback')}</span>
          <Button variant="outline" size="sm" onClick={() => void query.refetch()}>{t('state.retry')}</Button>
        </div>
      )}
      {query.isPending ? <DashboardGridSkeleton />
        : !data ? <StaticOverview />
        : data.layout.widgets.length === 0 ? <EmptyLayout onCustomize={() => setCustomize(true)} />
        : <DashboardGrid layout={data.layout} global={filters} />}
    </div>
  )
}
