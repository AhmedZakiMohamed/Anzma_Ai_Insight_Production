import type { CSSProperties } from 'react'
import { useOverview } from '@/api/hooks/useDashboard'
import { useModules } from '@/api/hooks/useModules'
import { widgetFilters, type DashboardFilters, type Layout } from '@/api/normalize'
import { ViewAllLink } from '@/components/dashboard/ViewAllLink'
import { WidgetBoundary } from '@/components/dashboard/WidgetBoundary'
import { UnsupportedWidget } from '@/components/dashboard/UnsupportedWidget'
import { WidgetFrame } from '@/components/dashboard/WidgetFrame'
import { HealthPanel } from './OverviewPanels'
import { hardFailed } from './panelState'
import { CELL_CLASS, cellStyle, instanceTitles, overrideText } from './gridLayout'
import { safeLayout } from './layoutEdit'
import { WIDGET_MODULE } from '@/lib/widgetModules'
import { ROW_UNIT_PX, usableConfig, WIDGETS } from './widgets'
import { scopeQuery } from './widgets/shared'

/** `/freshness?tab=gaps` + `?system=X` -> `?tab=gaps&system=X`. */
function mergeQuery(base: string, scope: string): string {
  const p = new URLSearchParams(base.split('?')[1] ?? '')
  new URLSearchParams(scope).forEach((v, k) => p.set(k, v))
  const s = p.toString()
  return s ? `?${s}` : ''
}

/** System health as a full-width band above the grid: the Overview's dominant element. Shown whenever the layout has the overview widget, with that widget's filters; a failed load is reported once, by the widget. */
function HealthBand({ filters }: { filters: DashboardFilters }) {
  const q = useOverview(filters)
  if (hardFailed(q)) return null
  return <HealthPanel query={q} />
}

/** 12-column grid with a fixed row unit. Each widget scrolls inside its own card; below md the widgets stack. */
export function DashboardGrid({ layout, global }: { layout: Layout; global: DashboardFilters }) {
  const { isModuleEnabled } = useModules()
  const overview = layout.widgets.find((w) => w.type === 'overview')
  const titles = instanceTitles(layout.widgets)
  const bandFilters = overview && widgetFilters(usableConfig(overview.config, WIDGETS.overview.supportsConfig), global)
  return (
    <div className="space-y-4">
      {bandFilters && <HealthBand filters={bandFilters} />}
      <div
        className="grid grid-cols-1 gap-4 md:grid-cols-12 md:auto-rows-[var(--row)]"
        style={{ '--row': `${ROW_UNIT_PX}px` } as CSSProperties}
      >
        {/* Widgets of a disabled module stay in the saved layout but are not drawn; the others keep their cells (gaps are not closed). */}
        {safeLayout(layout.widgets).filter((w) => isModuleEnabled(WIDGET_MODULE[w.type])).map((w) => {
          const def = WIDGETS[w.type]
          const cell = cellStyle(w)
          const place = CELL_CLASS
          if (!def) return <div key={w.instanceId} style={cell} className={place}><UnsupportedWidget id={w.type} /></div>
          const config = usableConfig(w.config, def.supportsConfig)
          const filters = widgetFilters(config, global)
          const title = titles.get(w.instanceId) ?? w.type
          const Body = def.component
          return (
            <div key={w.instanceId} style={cell} className={place}>
              <WidgetFrame
                title={title}
                overrides={overrideText(config, filters)}
                body={def.body}
                action={def.viewAllTo ? <ViewAllLink to={def.viewAllTo.split('?')[0] + mergeQuery(def.viewAllTo, scopeQuery(filters, def.supportsConfig))} title={title} /> : undefined}
                className="md:h-full"
              >
                <WidgetBoundary><Body filters={filters} widget={w} /></WidgetBoundary>
              </WidgetFrame>
            </div>
          )
        })}
      </div>
    </div>
  )
}
