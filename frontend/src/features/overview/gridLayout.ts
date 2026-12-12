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

/** Display name of a widget; ids this app does not know are named after the id. */
export const widgetTitle = (id: string) =>
  WIDGETS[id] ? t(WIDGET_TITLES[id] ?? WIDGETS[id].titleKey) : `${t('builder.unsupported.title')} (${id})`
