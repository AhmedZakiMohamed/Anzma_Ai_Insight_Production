import { Loader2, TriangleAlert } from 'lucide-react'
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { useBlocker } from 'react-router'
import { useDashboardFilters } from '@/api/hooks/useDashboard'
import { useModules } from '@/api/hooks/useModules'
import { usePermissions } from '@/api/hooks/usePermissions'
import { useRestoreDefaultLayout, useSaveLayout, useWidgetCatalog } from '@/api/hooks/useDashboardBuilder'
import { useResetDashboard, useSaveDashboardLayout } from '@/api/hooks/useDashboards'
import { dashboardErrorMessage } from '@/api/dashboardErrors'
import { isForbidden } from '@/api/errors'
import { systemToDb, type DashboardFilters, type Layout, type LayoutSource, type LayoutWidget, type WidgetConfig } from '@/api/normalize'
import { AdminConfirmDialog } from '@/components/admin/AdminConfirmDialog'
import { DiscardChangesDialog } from '@/components/admin/DiscardChangesDialog'
import { DisabledReason } from '@/components/admin/DisabledReason'
import { AppearancePanel } from '@/components/appearance/AppearancePanel'
import { AddWidgetPanel } from '@/components/dashboard/AddWidgetPanel'
import type { ScopeKey } from '@/components/dashboard/scopeRule'
import { Button } from '@/components/ui/button'
import { t, tf } from '@/lib/i18n'
import { EditGrid } from './EditGrid'
import { byPosition, widgetTitle } from './gridLayout'
import {
  firstFreeSlot, MAX_WIDGETS, moveBy, removeWidget, resizeBy, safeLayout, sameWidgets, setConfig, type Block, type Edit,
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
export function CustomizeMode({ layout, source, global, onExit, dashboardId, title, extra }: {
  layout: Layout; source: LayoutSource; global: DashboardFilters; onExit: () => void
  /** Edit this dashboard. Without it the default dashboard is edited through the original single-layout routes. */
  dashboardId?: number
  title?: string
  extra?: React.ReactNode
}) {
  const [widgets, setWidgets] = useState<LayoutWidget[]>(() => safeLayout(layout.widgets))
  const dirty = !sameWidgets(widgets, layout.widgets)
  const { isModuleEnabled } = useModules()
  const shown = (id: string) => isModuleEnabled(WIDGET_MODULE[id])
  const legacySave = useSaveLayout()
  const legacyRestore = useRestoreDefaultLayout()
  const idSave = useSaveDashboardLayout(dashboardId)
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
  const busy = save.isPending || restore.isPending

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
    if (edit.ok === false) return setBlocked({ id, text: blockText(edit.block, id, resize, widgetTitle) })
    edited(edit.widgets)
    announce(edit.swapped ? tf('builder.done.swapped', { title: widgetTitle(id), other: widgetTitle(edit.swapped) }) : ok(edit.widgets.find((w) => w.id === id)!))
  }
  const handlers = {
    onMove: (id: string, action: string, dx: number, dy: number) =>
      run(id, action, moveBy(widgets, id, dx, dy), false, (w) => tf('builder.done.moved', { title: widgetTitle(id), col: w.x + 1, row: w.y + 1 })),
    onResize: (id: string, action: string, dw: number, dh: number) => {
      const def = WIDGETS[id]
      run(id, action, resizeBy(widgets, id, dw, dh, def ? { w: def.minW, h: def.minH } : { w: 1, h: 1 }), true,
        (w) => tf('builder.done.resized', { title: widgetTitle(id), w: w.w, h: w.h }))
    },
    onConfig: (id: string, config: WidgetConfig, reset?: ScopeKey) => {
      const had = widgets.find((w) => w.id === id)?.config
      edited(setConfig(widgets, id, config))
      const cleared = !config.hours && !config.buildingCode && !config.systemCode && !!(had?.hours || had?.buildingCode || had?.systemCode)
      const base = tf(cleared ? 'builder.done.inherit' : 'builder.done.settings', { title: widgetTitle(id) })
      announce(reset ? `${base} ${tf('builder.done.scopeReset', { title: widgetTitle(id), key: t(reset === 'buildingCode' ? 'filter.building' : 'filter.system') })}` : base)
    },
    onRemove: (id: string) => {
      const order = [...widgets].sort(byPosition)
      const i = order.findIndex((w) => w.id === id)
      const next = order[i + 1] ?? order[i - 1]
      focusTarget.current = next ? { id: next.id, action: 'move-left' } : { id: '__add', action: 'heading' }
      edited(removeWidget(widgets, id))
      announce(tf('builder.done.removed', { title: widgetTitle(id) }))
    },
  }
  const add = (id: string) => {
    const def = WIDGETS[id]
    const slot = def && firstFreeSlot(widgets, def.defaultW, def.defaultH)
    if (!def || !slot) return setBlocked({ id: '__add', text: tf('builder.blocked.noSpace', { title: widgetTitle(id) }) })
    focusTarget.current = { id, action: 'move-left' }
    edited([...widgets, { id, ...slot, w: def.defaultW, h: def.defaultH, config: {} }])
    announce(tf('builder.done.added', { title: widgetTitle(id), col: slot.x + 1, row: slot.y + 1 }))
  }

  const entry = (id: string) => catalog.data?.find((c) => c.id === id)
  const allBuildings = (options.data?.buildings ?? []).map((b) => ({ value: b.code, label: b.name }))
  const allSystems = (options.data?.systems ?? []).map((s) => ({ value: systemToDb(s.code), label: t(`system.${s.code}`) }))
  const onScreen = new Set(widgets.map((w) => w.id))
  const addable = (catalog.data ?? []).filter((c) => WIDGETS[c.id] && shown(c.id) && !onScreen.has(c.id)).map((c) => ({ id: c.id, title: widgetTitle(c.id) }))

  const serverError = save.error ?? restore.error
  const onError = (e: Error) => { if (isForbidden(e)) setDenied(true) }
  const doSave = () => save.mutate({ ...layout, widgets: safeLayout(widgets) }, { onSuccess: onExit, onError })
  const doRestore = () => restore.mutate(undefined, { onSuccess: () => { setConfirmRestore(false); onExit() }, onError })
  const cancel = () => (dirty ? setConfirmCancel(true) : onExit())

  const saveReason = noPermission ?? (denied ? t('builder.denied') : !dirty ? t('builder.save.nothing') : undefined)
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
      <DisabledReason reason={restoreReason}>
        <Button variant="outline" size="sm" disabled={!!restoreReason || busy} onClick={() => setConfirmRestore(true)}>{t('builder.action.restore')}</Button>
      </DisabledReason>
    </div>
  )

  return (
    <div className="space-y-4">
      <OverviewHeader
        source={source}
        title={title}
        extra={<>{extra}{dirty ? <span className="inline-flex h-5 items-center rounded-sm border border-primary px-1.5 text-xs text-primary">{t('builder.unsaved')}</span> : null}</>}
        actions={actions}
      />
      {serverError && !isForbidden(serverError) && (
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
      {widgets.filter((w) => shown(w.id)).length === 0
        ? <p className="rounded-lg border border-dashed border-border-strong p-6 text-center text-sm text-muted">{t('builder.edit.empty')}</p>
        : <EditGrid widgets={widgets.filter((w) => shown(w.id))} global={global} handlers={handlers} scopesOf={(id) => entry(id)?.scopes} blocked={blocked}
            buildings={allBuildings} systems={allSystems} />}

      <AdminConfirmDialog
        open={confirmRestore}
        pending={restore.isPending}
        title={t('builder.restore.title')}
        body={t(dashboardId === undefined ? 'builder.restore.body' : 'dashboards.reset.body')}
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
