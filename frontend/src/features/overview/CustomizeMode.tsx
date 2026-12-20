import { Loader2, TriangleAlert } from 'lucide-react'
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { useBlocker } from 'react-router'
import { useDashboardFilters } from '@/api/hooks/useDashboard'
import { useModules } from '@/api/hooks/useModules'
import { usePermissions } from '@/api/hooks/usePermissions'
import { useRestoreDefaultLayout, useSaveLayout, useWidgetCatalog } from '@/api/hooks/useDashboardBuilder'
import { useDashboards, useResetDashboard, useSaveDashboardLayout, useSaveDraftAsCopy } from '@/api/hooks/useDashboards'
import { isOwned } from '@/api/normalize'
import { useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router'
import { keys } from '@/api/keys'
import { dashboardErrorMessage, isSaveConflict } from '@/api/dashboardErrors'
import { isForbidden } from '@/api/errors'
import { systemToDb, type DashboardFilters, type Layout, type LayoutFilters, type LayoutSource, type LayoutWidget, type WidgetConfig } from '@/api/normalize'
import { AdminConfirmDialog } from '@/components/admin/AdminConfirmDialog'
import { DiscardChangesDialog } from '@/components/admin/DiscardChangesDialog'
import { DisabledReason } from '@/components/admin/DisabledReason'
import { AppearancePanel } from '@/components/appearance/AppearancePanel'
import { AddWidgetPanel } from '@/components/dashboard/AddWidgetPanel'
import { DashboardFiltersPanel } from '@/components/dashboard/DashboardFiltersPanel'
import { HOURS_OPTIONS } from '@/components/filters/useDashboardParams'
import type { ScopeKey } from '@/components/dashboard/scopeRule'
import { Button } from '@/components/ui/button'
import { t, tf } from '@/lib/i18n'
import { EditGrid } from './EditGrid'
import { byPosition, instanceTitles, widgetTitle } from './gridLayout'
import {
  firstFreeSlot, MAX_WIDGETS, moveBy, newInstanceId, removeWidget, resizeBy, safeLayout, sameFilters, sameWidgets, setConfig, SINGLE_INSTANCE_TYPES,
  type Block, type Edit,
} from './layoutEdit'
import { OverviewHeader } from './OverviewHeader'
import { WIDGET_MODULE } from '@/lib/widgetModules'
import { WIDGETS } from './widgets'

const NBSP = ' '

function blockText(b: Block, id: string, resize: boolean, titleOf: (id: string) => string): string {
  const title = titleOf(id)
  const dim = (d: 'w' | 'h') => (d === 'w' ? t('builder.dim.width') : t('builder.dim.height'))
  switch (b.kind) {
    case 'bounds': return tf('builder.blocked.bounds', { title })
    case 'overlap': return tf(resize ? 'builder.blocked.resizeOverlap' : 'builder.blocked.overlap', { title, other: titleOf(b.otherId) })
    case 'min': return tf('builder.blocked.min', { title, dim: dim(b.dim), n: b.n })
    case 'max': return tf('builder.blocked.max', { title, dim: dim(b.dim), n: b.n })
  }
}

/** Customize mode: a local draft of the layout, edited with buttons only (no dragging), saved or discarded as a whole. */
export function CustomizeMode({ layout, source, global, onExit, dashboardId, title, extra, onFiltersSaved, access = 'owner', version, hiddenCount = 0, ownerName }: {
  layout: Layout; source: LayoutSource; global: DashboardFilters; onExit: () => void
  /** Edit this dashboard. Without it the default dashboard is edited through the original single-layout routes. */
  dashboardId?: number
  title?: string
  extra?: React.ReactNode
  /** Called INSTEAD of onExit after a save that changed the dashboard's saved filters: the page shows them and leaves customize mode in one step. */
  onFiltersSaved?: (filters: LayoutFilters) => void
  /** Your access: an editor changes the layout only (no reset), and cannot save while content is hidden from them. */
  access?: 'owner' | 'edit' | 'view'
  /** The dashboard version you opened; sent as If-Match so a save over someone else's newer save is refused. */
  version?: number
  hiddenCount?: number
  ownerName?: string
}) {
  const [widgets, setWidgets] = useState<LayoutWidget[]>(() => safeLayout(layout.widgets))
  const [filters, setFilters] = useState<LayoutFilters>(() => layout.filters)
  const dirty = !sameWidgets(widgets, layout.widgets) || !sameFilters(filters, layout.filters)
  const titles = instanceTitles(widgets)
  const titleOf = (instanceId: string) => titles.get(instanceId) ?? instanceId
  const typeOf = (instanceId: string) => widgets.find((w) => w.instanceId === instanceId)?.type ?? instanceId
  const { isModuleEnabled } = useModules()
  const shown = (id: string) => isModuleEnabled(WIDGET_MODULE[id])
  const legacySave = useSaveLayout()
  const legacyRestore = useRestoreDefaultLayout()
  const idSave = useSaveDashboardLayout(dashboardId, version)
  const saveCopy = useSaveDraftAsCopy()
  const dashList = useDashboards()
  const sharedCount = dashList.data?.dashboards.find((d) => d.id === dashboardId)?.sharedWithCount ?? 0
  const atLimit = dashList.data ? dashList.data.dashboards.filter(isOwned).length >= dashList.data.max : false
  const qc = useQueryClient()
  const navigate = useNavigate()
  const editor = access === 'edit'
  const idReset = useResetDashboard(dashboardId)
  const save = dashboardId === undefined ? legacySave : idSave
  const restore = dashboardId === undefined ? legacyRestore : idReset
  const catalog = useWidgetCatalog()
  const options = useDashboardFilters()
  const [notice, setNotice] = useState('')
  const [blocked, setBlocked] = useState<{ id: string; text: string } | null>(null)
  const [confirmRestore, setConfirmRestore] = useState(false)
  const [confirmCancel, setConfirmCancel] = useState(false)
  const [denied, setDenied] = useState(false)
  const focusTarget = useRef<{ id: string; action: string } | null>(null)
  const noPermission = usePermissions().denyReason('dashboard.customize')
  const busy = save.isPending || restore.isPending || saveCopy.isPending

  // `widgets` is the whole draft, including widgets of disabled modules: they are not drawn or editable here, but they
  // stay in the draft, so Save sends them unchanged and add/move never overlap them.
  // Leaving the screen with unsaved changes asks first. Filter changes stay on the same path and are not blocked.
  const blocker = useBlocker(({ currentLocation, nextLocation }) => dirty && !busy && currentLocation.pathname !== nextLocation.pathname)
  useEffect(() => {
    if (!dirty) return
    const warn = (e: BeforeUnloadEvent) => e.preventDefault()
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [dirty])

  // Put keyboard focus back on the control that was used (or the next sensible one) once the grid has re-rendered.
  useLayoutEffect(() => {
    const f = focusTarget.current
    if (!f) return
    focusTarget.current = null
    document.querySelector<HTMLElement>(`[data-widget="${CSS.escape(f.id)}"] [data-action="${f.action}"]`)?.focus()
  })

  const announce = (text: string) =>
    // The same sentence twice in a row would not be re-announced; a trailing non-breaking space makes it a new message.
    setNotice((p) => (p === text ? text + NBSP : text))
  const edited = (next: LayoutWidget[]) => {
    setBlocked(null)
    setWidgets(next)
    if (save.isError) save.reset()
  }

  const run = (id: string, action: string, edit: Edit, resize: boolean, ok: (w: LayoutWidget) => string) => {
    focusTarget.current = { id, action }
    // A rejection is shown (and announced, it is role="alert") inside the widget's own card.
    if (edit.ok === false) return setBlocked({ id, text: blockText(edit.block, id, resize, titleOf) })
    edited(edit.widgets)
    announce(edit.swapped ? tf('builder.done.swapped', { title: titleOf(id), other: titleOf(edit.swapped) }) : ok(edit.widgets.find((w) => w.instanceId === id)!))
  }
  const handlers = {
    onMove: (id: string, action: string, dx: number, dy: number) =>
      run(id, action, moveBy(widgets, id, dx, dy), false, (w) => tf('builder.done.moved', { title: titleOf(id), col: w.x + 1, row: w.y + 1 })),
    onResize: (id: string, action: string, dw: number, dh: number) => {
      const def = WIDGETS[typeOf(id)]
      run(id, action, resizeBy(widgets, id, dw, dh, def ? { w: def.minW, h: def.minH } : { w: 1, h: 1 }), true,
        (w) => tf('builder.done.resized', { title: titleOf(id), w: w.w, h: w.h }))
    },
    onConfig: (id: string, config: WidgetConfig, reset?: ScopeKey) => {
      const had = widgets.find((w) => w.instanceId === id)?.config
      edited(setConfig(widgets, id, config))
      const cleared = !config.hours && !config.buildingCode && !config.systemCode && !!(had?.hours || had?.buildingCode || had?.systemCode)
      const base = tf(cleared ? 'builder.done.inherit' : 'builder.done.settings', { title: titleOf(id) })
      announce(reset ? `${base} ${tf('builder.done.scopeReset', { title: titleOf(id), key: t(reset === 'buildingCode' ? 'filter.building' : 'filter.system') })}` : base)
    },
    onRemove: (id: string) => {
      const order = [...widgets].sort(byPosition)
      const i = order.findIndex((w) => w.instanceId === id)
      const next = order[i + 1] ?? order[i - 1]
      focusTarget.current = next ? { id: next.instanceId, action: 'move-left' } : { id: '__add', action: 'heading' }
      edited(removeWidget(widgets, id))
      announce(tf('builder.done.removed', { title: titleOf(id) }))
    },
  }
  const add = (type: string) => {
    const def = WIDGETS[type]
    const slot = def && firstFreeSlot(widgets, def.defaultW, def.defaultH)
    if (!def || !slot) return setBlocked({ id: '__add', text: tf('builder.blocked.noSpace', { title: widgetTitle(type) }) })
    const instanceId = newInstanceId(type, widgets.map((w) => w.instanceId))
    const next = [...widgets, { instanceId, type, ...slot, w: def.defaultW, h: def.defaultH, config: {} }]
    focusTarget.current = { id: instanceId, action: 'move-left' }
    edited(next)
    announce(tf('builder.done.added', { title: instanceTitles(next).get(instanceId) ?? widgetTitle(type), col: slot.x + 1, row: slot.y + 1 }))
  }

  const entry = (id: string) => catalog.data?.find((c) => c.id === id)
  const allBuildings = (options.data?.buildings ?? []).map((b) => ({ value: b.code, label: b.name }))
  const allSystems = (options.data?.systems ?? []).map((s) => ({ value: systemToDb(s.code), label: t(`system.${s.code}`) }))
  const onScreen = new Set(widgets.map((w) => w.type))
  // Overview and the Assistant can be placed once; every other type can be placed again.
  const addable = (catalog.data ?? [])
    .filter((c) => WIDGETS[c.id] && shown(c.id) && !(SINGLE_INSTANCE_TYPES.includes(c.id) && onScreen.has(c.id)))
    .map((c) => ({ id: c.id, title: widgetTitle(c.id), placed: onScreen.has(c.id) }))

  const serverError = save.error ?? restore.error
  const onError = (e: Error) => { if (isForbidden(e)) setDenied(true) }
  const trimmed = (ws: LayoutWidget[]) => ws.map((w) => (w.config.title ? { ...w, config: { ...w.config, title: w.config.title.trim() || undefined } } : w))
  const doSave = () => save.mutate({ ...layout, widgets: trimmed(safeLayout(widgets)), filters }, {
    onSuccess: () => (onFiltersSaved && !sameFilters(filters, layout.filters) ? onFiltersSaved(filters) : onExit()), onError,
  })
  const doRestore = () => restore.mutate(undefined, { onSuccess: () => { setConfirmRestore(false); onExit() }, onError })
  const cancel = () => (dirty ? setConfirmCancel(true) : onExit())

  const hiddenBlock = hiddenCount > 0   // owners and editors alike: the server refuses this save too (nothing hidden is ever deleted)
  const saveReason = noPermission ?? (denied ? t('builder.denied') : hiddenBlock ? t('share.hiddenBlock.title') : !dirty ? t('builder.save.nothing') : undefined)
  const restoreReason = noPermission ?? (denied ? t('builder.denied') : source === 'default' && !dirty ? t('builder.restore.already') : undefined)

  const actions = (
    <div className="flex flex-wrap items-center gap-2">
      <DisabledReason reason={saveReason}>
        <Button size="sm" disabled={!!saveReason || busy} aria-busy={save.isPending} onClick={doSave}>
          {save.isPending && <Loader2 className="animate-spin motion-reduce:animate-none" aria-hidden />}
          {t('builder.action.save')}
        </Button>
      </DisabledReason>
      <Button variant="outline" size="sm" disabled={busy} onClick={cancel}>{t('builder.action.cancel')}</Button>
      <AppearancePanel />
      {!editor && (
        <DisabledReason reason={restoreReason}>
          <Button variant="outline" size="sm" disabled={!!restoreReason || busy} onClick={() => setConfirmRestore(true)}>{t('builder.action.restore')}</Button>
        </DisabledReason>
      )}
    </div>
  )

  return (
    <div className="space-y-4">
      <OverviewHeader
        source={source}
        title={title}
        extra={<>{extra}{access !== 'owner' && <span className="inline-flex h-5 items-center rounded-sm border border-border-strong bg-surface-2 px-1.5 text-xs text-muted">{ownerName ? `${ownerName} · ${t('dashboards.access.edit')}` : t('dashboards.access.edit')}</span>}{dirty ? <span className="inline-flex h-5 items-center rounded-sm border border-primary px-1.5 text-xs text-primary">{t('builder.unsaved')}</span> : null}</>}
        actions={actions}
      />
      {hiddenBlock && !isSaveConflict(save.error) && (
        <div role="status" className="space-y-2 rounded-md border border-border bg-surface-2 px-3 py-2 text-sm text-muted">
          <p>{tf('share.hidden', { n: hiddenCount })} {t('share.hidden.edit')}</p>
          <Button variant="outline" size="sm" disabled={busy || atLimit} title={atLimit ? tf('dashboards.limit', { max: dashList.data?.max ?? 20 }) : undefined} aria-busy={saveCopy.isPending}
            onClick={() => saveCopy.mutate({ name: title ?? t('page.overview.title'), layout: { ...layout, widgets: trimmed(safeLayout(widgets)), filters } }, { onSuccess: (r) => { onExit(); navigate(`/dashboards/${r.info.id}`) } })}>
            {t('share.conflict.copy')}
          </Button>
          {atLimit && <p className="text-xs">{tf('dashboards.limit', { max: dashList.data?.max ?? 20 })}</p>}
        </div>
      )}
      {isSaveConflict(save.error) && (
        <div role="alert" className="space-y-2 rounded-md border border-critical bg-critical-bg px-3 py-2 text-sm text-critical">
          <p className="flex items-start gap-2 font-medium"><TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden />{save.error.code === 'DASHBOARD_HIDDEN_CONTENT' ? t('share.hiddenBlock.title') : t('share.conflict.title')}</p>
          <p>{dashboardErrorMessage(save.error)}</p>
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" size="sm" disabled={busy} onClick={() => { void qc.invalidateQueries({ queryKey: keys.dashboardBuilder.dashboards }); onExit() }}>{t('share.conflict.reload')}</Button>
            <Button variant="outline" size="sm" disabled={busy || atLimit} title={atLimit ? tf('dashboards.limit', { max: dashList.data?.max ?? 20 }) : undefined} aria-busy={saveCopy.isPending}
              onClick={() => saveCopy.mutate({ name: title ?? t('page.overview.title'), layout: { ...layout, widgets: trimmed(safeLayout(widgets)), filters } }, { onSuccess: (r) => { onExit(); navigate(`/dashboards/${r.info.id}`) } })}>
              {t('share.conflict.copy')}
            </Button>
          </div>
          {atLimit && <p className="text-xs">{tf('dashboards.limit', { max: dashList.data?.max ?? 20 })}</p>}
        </div>
      )}
      {serverError && !isForbidden(serverError) && !isSaveConflict(serverError) && (
        <p role="alert" className="flex items-start gap-2 rounded-md border border-critical bg-critical-bg px-3 py-2 text-sm text-critical">
          <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden />
          {dashboardErrorMessage(serverError)}
        </p>
      )}
      {denied && <p role="status" className="rounded-md border border-border bg-surface-2 px-3 py-2 text-sm text-muted">{t('builder.denied')} {t('builder.denied.draft')}</p>}
      <p className="text-sm text-muted">{t('builder.edit.help')}</p>
      <p role="status" aria-live="polite" className="sr-only">{notice}</p>

      <AddWidgetPanel
        pending={catalog.isPending}
        error={catalog.error}
        items={addable}
        blocked={blocked?.id === '__add' ? blocked.text : undefined}
        full={widgets.length >= MAX_WIDGETS}
        onAdd={add}
        onRetry={() => void catalog.refetch()}
      />
      <DashboardFiltersPanel
        filters={filters}
        hoursChoices={HOURS_OPTIONS}
        buildings={allBuildings}
        systems={allSystems}
        onChange={(next) => { setFilters(next); if (save.isError) save.reset() }}
        onUseCurrent={() => {
          setFilters({ hours: global.hours, buildingCode: global.building, systemCode: global.systemType ? systemToDb(global.systemType) : undefined })
          if (save.isError) save.reset()
        }}
      />
      {widgets.filter((w) => shown(w.type)).length === 0
        ? <p className="rounded-lg border border-dashed border-border-strong p-6 text-center text-sm text-muted">{t('builder.edit.empty')}</p>
        : <EditGrid widgets={widgets.filter((w) => shown(w.type))} allWidgets={widgets} global={global} handlers={handlers} scopesOf={(type) => entry(type)?.scopes} blocked={blocked}
            buildings={allBuildings} systems={allSystems} />}

      <AdminConfirmDialog
        open={confirmRestore}
        pending={restore.isPending}
        title={t('builder.restore.title')}
        body={t(dashboardId === undefined ? 'builder.restore.body' : 'dashboards.reset.body') + (sharedCount > 0 ? ` ${tf('dashboards.reset.shared', { n: sharedCount })}` : '')}
        confirmLabel={t('builder.action.restore')}
        destructive
        onOpenChange={setConfirmRestore}
        onConfirm={doRestore}
      >
        {dirty && <p className="text-sm text-muted">{t('builder.restore.dirty')}</p>}
        {restore.isError && <p role="alert" className="text-sm text-critical">{dashboardErrorMessage(restore.error)}</p>}
      </AdminConfirmDialog>
      <DiscardChangesDialog open={confirmCancel} onKeep={() => setConfirmCancel(false)} onDiscard={onExit} />
      <DiscardChangesDialog open={blocker.state === 'blocked'} onKeep={() => blocker.reset?.()} onDiscard={() => blocker.proceed?.()} />
    </div>
  )
}
