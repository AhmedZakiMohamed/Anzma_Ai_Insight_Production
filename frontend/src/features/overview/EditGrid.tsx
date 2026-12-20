import { TriangleAlert, ArrowDown, ArrowLeft, ArrowRight, ArrowUp, FoldHorizontal, FoldVertical, Trash2, UnfoldHorizontal, UnfoldVertical } from 'lucide-react'
import type { CSSProperties } from 'react'
import { widgetFilters, type DashboardFilters, type LayoutWidget, type WidgetConfig } from '@/api/normalize'
import { ToolButton, ToolGroup, WidgetToolbar } from '@/components/dashboard/WidgetToolbar'
import { WidgetPreview } from '@/components/dashboard/WidgetPreview'
import { WidgetFrame } from '@/components/dashboard/WidgetFrame'
import { WidgetSettings, type Option } from '@/components/dashboard/WidgetSettings'
import type { ScopeKey, ScopePair } from '@/components/dashboard/scopeRule'
import { t, tf } from '@/lib/i18n'
import { byPosition, CELL_CLASS, cellStyle, instanceTitles, overrideText, widgetTitle } from './gridLayout'
import { ROW_UNIT_PX, usableConfig, WIDGETS } from './widgets'

export interface EditHandlers {
  onMove: (id: string, action: string, dx: number, dy: number) => void
  onResize: (id: string, action: string, dw: number, dh: number) => void
  onConfig: (id: string, config: WidgetConfig, reset?: ScopeKey) => void
  onRemove: (id: string) => void
}

/** Grid in edit mode: same placement as the read grid, but each cell shows a summary and a keyboard-operable toolbar instead of live data. */
export function EditGrid({ widgets, allWidgets, global, scopesOf, buildings, systems, blocked, handlers }: {
  /** The placements drawn (those of enabled modules). */
  widgets: LayoutWidget[]
  /** The whole draft, used to number repeated types. */
  allWidgets: LayoutWidget[]
  global: DashboardFilters
  /** Catalogue scope pairs per widget TYPE (undefined while the catalogue loads). */
  scopesOf: (type: string) => ScopePair[] | undefined
  buildings: Option[]
  systems: Option[]
  /** The last rejected action, shown inside that widget's card until the next successful one. */
  blocked: { id: string; text: string } | null
  handlers: EditHandlers
}) {
  // Titles come from the whole draft (also placements of disabled modules), so "Alerts (2)" keeps its number.
  const titles = instanceTitles(allWidgets)
  return (
    <div className="relative">
      {/* faint 12-column guide behind the cards (md and up, where the grid applies) */}
      <div aria-hidden className="pointer-events-none absolute inset-0 hidden grid-cols-12 gap-4 md:grid">
        {Array.from({ length: 12 }, (_, i) => <div key={i} className="rounded-sm bg-surface-2 opacity-60" />)}
      </div>
    <div className="relative grid grid-cols-1 gap-4 md:grid-cols-12 md:auto-rows-[var(--row)]" style={{ '--row': `${ROW_UNIT_PX}px` } as CSSProperties}>
      {[...widgets].sort(byPosition).map((w) => {
        const def = WIDGETS[w.type]
        const title = titles.get(w.instanceId) ?? widgetTitle(w.type)
        const support = def?.supportsConfig
        const config = support ? usableConfig(w.config, support) : {}
        const own = overrideText(config, widgetFilters(config, global))
        // Left/right are physical: the grid mirrors in RTL, so the column step flips.
        const flip = document.documentElement.dir === 'rtl' ? -1 : 1
        return (
          <div key={w.instanceId} data-widget={w.instanceId} style={cellStyle(w)} className={`${CELL_CLASS} relative`}>
            <WidgetFrame title={title} overrides={own} className="border-dashed border-border-strong md:h-full">
              <div className="flex min-h-full flex-col">
              <WidgetToolbar label={tf('builder.tool.group', { title })}>
                <ToolGroup legend label={t('builder.tool.move')}>
                  <ToolButton action="move-left" label={tf('builder.tool.left', { title })} onClick={() => handlers.onMove(w.instanceId, 'move-left', -flip, 0)}><ArrowLeft aria-hidden /></ToolButton>
                  <ToolButton action="move-right" label={tf('builder.tool.right', { title })} onClick={() => handlers.onMove(w.instanceId, 'move-right', flip, 0)}><ArrowRight aria-hidden /></ToolButton>
                  <ToolButton action="move-up" label={tf('builder.tool.up', { title })} onClick={() => handlers.onMove(w.instanceId, 'move-up', 0, -1)}><ArrowUp aria-hidden /></ToolButton>
                  <ToolButton action="move-down" label={tf('builder.tool.down', { title })} onClick={() => handlers.onMove(w.instanceId, 'move-down', 0, 1)}><ArrowDown aria-hidden /></ToolButton>
                </ToolGroup>
                <ToolGroup legend label={t('builder.tool.resize')}>
                  <ToolButton action="narrower" label={tf('builder.tool.narrower', { title })} onClick={() => handlers.onResize(w.instanceId, 'narrower', -1, 0)}><FoldHorizontal aria-hidden /></ToolButton>
                  <ToolButton action="wider" label={tf('builder.tool.wider', { title })} onClick={() => handlers.onResize(w.instanceId, 'wider', 1, 0)}><UnfoldHorizontal aria-hidden /></ToolButton>
                  <ToolButton action="shorter" label={tf('builder.tool.shorter', { title })} onClick={() => handlers.onResize(w.instanceId, 'shorter', 0, -1)}><FoldVertical aria-hidden /></ToolButton>
                  <ToolButton action="taller" label={tf('builder.tool.taller', { title })} onClick={() => handlers.onResize(w.instanceId, 'taller', 0, 1)}><UnfoldVertical aria-hidden /></ToolButton>
                </ToolGroup>
                <ToolGroup label={t('builder.tool.more')}>
                  {def && support && (
                    <WidgetSettings
                      widgetId={w.instanceId}
                      title={title}
                      defaultTitle={widgetTitle(w.type)}
                      config={w.config}
                      support={support}
                      scopes={scopesOf(w.type)}
                      buildings={buildings}
                      systems={systems}
                      onChange={(next, reset) => handlers.onConfig(w.instanceId, next, reset)}
                    />
                  )}
                  <ToolButton action="remove" label={tf('builder.tool.remove', { title })} onClick={() => handlers.onRemove(w.instanceId)}><Trash2 aria-hidden /></ToolButton>
                </ToolGroup>
              </WidgetToolbar>
              {blocked?.id === w.instanceId && (
                <p role="alert" aria-live="assertive" className="mt-2 flex items-start gap-1.5 rounded-sm border border-critical bg-critical-bg px-2 py-1 text-xs text-critical">
                  <TriangleAlert className="mt-0.5 size-3 shrink-0" aria-hidden />
                  {blocked.text}
                </p>
              )}
              <p className="mt-2 text-xs text-muted">
                {[tf('builder.edit.size', { w: w.w, h: w.h }), tf('builder.edit.position', { col: w.x + 1, row: w.y + 1 }),
                  own ? tf('builder.edit.own', { list: own }) : t('builder.edit.inherit'), ...(def ? [] : [t('builder.unsupported.body')])].join(' · ')}
              </p>
              <div className="mt-2 flex min-h-0 flex-1 flex-col"><WidgetPreview kind={def?.preview ?? 'soon'} /></div>
              </div>
            </WidgetFrame>
          </div>
        )
      })}
    </div>
    </div>
  )
}
