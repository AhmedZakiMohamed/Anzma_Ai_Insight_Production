import type { CSSProperties } from 'react'
import { hasOverrides, type DashboardFilters, type LayoutWidget, type WidgetConfig } from '@/api/normalize'
import { formatHours } from '@/lib/format'
import { t, type MessageKey } from '@/lib/i18n'
import { WIDGETS } from './widgets'

/** Reading order: top to bottom, then start to end. Also the stacking order below the md breakpoint. */
export const byPosition = (a: LayoutWidget, b: LayoutWidget) => a.y - b.y || a.x - b.x

/** Grid cell of a widget; applied from md up, below md the cells stack. */
export const cellStyle = (w: LayoutWidget) =>
  ({ '--gc': `${w.x + 1} / span ${w.w}`, '--gr': `${w.y + 1} / span ${w.h}` }) as CSSProperties
export const CELL_CLASS = 'min-h-0 md:[grid-column:var(--gc)] md:[grid-row:var(--gr)] max-md:min-h-60'

/** Short text for the "own filters" marker: the widget's own settings, or a generic label. */
export function overrideText(c: WidgetConfig, filters: DashboardFilters): string | undefined {
  if (!hasOverrides(c)) return undefined
  return [
    c.hours ? formatHours(c.hours) : undefined,
    c.systemCode && filters.systemType ? t(`system.${filters.systemType}`) : undefined,
    c.buildingCode,
  ].filter(Boolean).join(', ') || t('builder.override.badge')
}

/**
 * Local display names that replace the catalog title. API ids are not renamed.
 * TODO: read display titles from the backend catalog (GET /widgets) and drop this map.
 */
const WIDGET_TITLES: Partial<Record<string, MessageKey>> = { overview: 'builder.widget.overview.display' }

/** Display name of a widget TYPE; types this app does not know are named after the type. */
export const widgetTitle = (type: string) =>
  WIDGETS[type] ? t(WIDGET_TITLES[type] ?? WIDGETS[type].titleKey) : `${t('builder.unsupported.title')} (${type})`

/**
 * Name of every placement, by instance id: its own title when it has one, otherwise the type's name. When a type is placed more
 * than once, placements without their own title are numbered "Alerts (2)" in layout order, so cards and announcements stay distinguishable.
 */
export function instanceTitles(widgets: LayoutWidget[]): Map<string, string> {
  const perType = new Map<string, LayoutWidget[]>()
  for (const w of widgets) perType.set(w.type, [...(perType.get(w.type) ?? []), w])
  const out = new Map<string, string>()
  for (const [type, list] of perType) {
    list.forEach((w, i) => out.set(w.instanceId, w.config.title ?? (list.length > 1 ? `${widgetTitle(type)} (${i + 1})` : widgetTitle(type))))
  }
  return out
}
