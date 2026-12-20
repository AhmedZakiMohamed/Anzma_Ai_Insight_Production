import { useEffect, useRef } from 'react'
import { Link, useNavigate, useParams } from 'react-router'
import { useLayout, useWidgetCatalog } from '@/api/hooks/useDashboardBuilder'
import { useDashboard, useDashboards } from '@/api/hooks/useDashboards'
import { isApiError } from '@/api/errors'
import { isOwned } from '@/api/normalize'
import { usePermissions } from '@/api/hooks/usePermissions'
import { useSaveDraftAsCopy } from '@/api/hooks/useDashboards'
import type { LayoutResult } from '@/api/normalize'
import { CustomizeButton } from '@/components/dashboard/CustomizeButton'
import { DashboardGridSkeleton } from '@/components/dashboard/DashboardGridSkeleton'
import { DashboardSwitcher } from '@/components/dashboard/DashboardSwitcher'
import { useDashboardParams } from '@/components/filters/useDashboardParams'
import { EmptyState } from '@/components/states'
import { Button } from '@/components/ui/button'
import { t, tf } from '@/lib/i18n'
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
  const routeId = idParam === undefined ? undefined : /^[1-9]\d{0,15}$/.test(idParam) ? Number(idParam) : null
  const { filters } = useDashboardParams()
  const list = useDashboards()
  // `/` follows the default. When that default is one SHARED with you (your own choice, stored for you only) it is opened by id,
  // because the original single-layout routes only ever serve your own UNSHARED default (they cannot check for changes made by others).
  const sharedHome = routeId === undefined ? list.data?.dashboards.find((d) => d.id === list.data?.defaultId && (!isOwned(d) || (d.sharedWithCount ?? 0) > 0)) : undefined
  const dashboardId = routeId ?? sharedHome?.id
  const byId = dashboardId !== undefined
  const legacy = useLayout(routeId === undefined && !list.isPending && !sharedHome)
  const detail = useDashboard(typeof dashboardId === 'number' ? dashboardId : undefined)
  const [customize, setCustomize] = useCustomizeParam()
  const applySaved = useApplySavedFilters()

  const query = byId ? detail : legacy
  const data: LayoutResult | undefined = byId ? (detail.data && { layout: detail.data.layout, source: 'custom' }) : legacy.data
  const currentId = byId ? (typeof dashboardId === 'number' ? dashboardId : null) : list.data?.defaultId ?? null
  const info = list.data?.dashboards.find((d) => d.id === currentId)
  const title = info?.name
  const access = byId ? detail.data?.info.access ?? info?.access ?? 'owner' : 'owner'
  const hidden = byId ? detail.data?.hiddenWidgetCount ?? 0 : 0
  const saveCopy = useSaveDraftAsCopy()
  const canCreate = usePermissions().can('dashboard.customize')
  const atLimit = list.data ? list.data.dashboards.filter(isOwned).length >= list.data.max : false
  const navigate = useNavigate()
  const makeCopy = () => data && saveCopy.mutate({ name: title ?? t('page.overview.title'), layout: data.layout }, { onSuccess: (r) => navigate(`/dashboards/${r.info.id}`) })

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

  if (routeId === null || (byId && ( (detail.isError && isApiError(detail.error) && detail.error.status === 404)))) {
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

  // View-only access never opens customize mode (the server refuses the save too).
  if (customize && data && access !== 'view') {
    return <CustomizeMode layout={data.layout} source={data.source} global={filters} onExit={() => setCustomize(false)}
      dashboardId={byId ? currentId ?? undefined : undefined} title={title} extra={switcher}
      access={access} version={byId ? detail.data?.info.version : undefined} hiddenCount={hidden} ownerName={info?.ownerName ?? undefined}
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
            {access === 'view'
              ? <>
                <Button variant="outline" size="sm" disabled={!data || saveCopy.isPending || !canCreate || atLimit} onClick={makeCopy}>{t('dashboards.action.saveCopy')}</Button>
                {(!canCreate || atLimit) && <span className="text-xs text-muted">{!canCreate ? t('perm.missing') : tf('dashboards.limit', { max: list.data?.max ?? 20 })}</span>}
              </>
              : <CustomizeButton onClick={() => setCustomize(true)} disabledReason={data ? undefined : t('builder.customize.unavailable')} />}
          </div>
        }
      />
      {access !== 'owner' && (
        <p role="status" className="rounded-md border border-border bg-surface-2 px-3 py-2 text-sm text-muted">
          {tf(access === 'edit' ? 'share.banner.edit' : 'share.banner.view', { owner: info?.ownerName ?? '' })}
        </p>
      )}
      {hidden > 0 && <p role="status" className="rounded-md border border-border bg-surface-2 px-3 py-2 text-sm text-muted">{tf('share.hidden', { n: hidden })}</p>}
      <ActiveScope />
      {fallback && (
        <div role="status" className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-border bg-surface-2 px-3 py-2 text-sm text-muted">
          <span>{t('builder.fallback')}</span>
          <Button variant="outline" size="sm" onClick={() => void query.refetch()}>{t('state.retry')}</Button>
        </div>
      )}
      {query.isPending ? <DashboardGridSkeleton />
        : !data ? <StaticOverview />
        : data.layout.widgets.length === 0 ? (access === 'view' ? <div className="rounded-lg border border-border bg-surface"><EmptyState title={t('builder.empty.title')} /></div> : <EmptyLayout onCustomize={() => setCustomize(true)} />)
        : <DashboardGrid layout={data.layout} global={filters} />}
    </div>
  )
}
