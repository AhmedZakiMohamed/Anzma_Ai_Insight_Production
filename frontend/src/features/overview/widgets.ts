import type { ComponentType } from 'react'
import type { DashboardFilters, LayoutWidget, WidgetConfig } from '@/api/normalize'
import type { FrameBody } from '@/components/dashboard/WidgetFrame'
import type { PreviewKind } from '@/components/dashboard/WidgetPreview'
import { NotAvailableWidget } from '@/components/dashboard/NotAvailableWidget'
import type { MessageKey } from '@/lib/i18n'
import { minSize, preferredSize } from './widgetSizes'
import { AlertsWidget } from './widgets/AlertsWidget'
import { ChatWidget } from './widgets/ChatWidget'
import { DataGapsWidget } from './widgets/DataGapsWidget'
import { EquipmentWidget } from './widgets/EquipmentWidget'
import { FreshnessWidget } from './widgets/FreshnessWidget'
import { IncidentsWidget } from './widgets/IncidentsWidget'
import { OverviewWidget } from './widgets/OverviewWidget'
import { TrendsWidget } from './widgets/TrendsWidget'

// ---- Grid constants (single place) ----
export const GRID_COLUMNS = 12
/** Height of one grid row in px; a widget is `h` rows tall. */
export const ROW_UNIT_PX = 80

export interface WidgetProps {
  /** Global filters with this widget's own hours/building/system already applied. */
  filters: DashboardFilters
  widget: LayoutWidget
}

/**
 * Which of a widget's config keys its data hook accepts. The server accepts all three on any widget; this is a client decision.
 * GET /widgets does not say which keys a widget uses, so keep this in sync with the hooks by hand.
 */
export interface ConfigSupport {
  hours: boolean
  building: boolean
  system: boolean
}

export interface WidgetDef {
  titleKey: MessageKey
  component: ComponentType<WidgetProps>
  minW: number
  minH: number
  defaultW: number
  defaultH: number
  supportsConfig: ConfigSupport
  /** Full screen this widget summarizes ("View all"). None for widgets without a destination page. */
  viewAllTo?: string
  body: FrameBody
  /** Stand-in drawn in customize mode. */
  preview: PreviewKind
}

/** Settings the widget cannot use are ignored, even if the server stored them. */
export function usableConfig(c: WidgetConfig, s: ConfigSupport): WidgetConfig {
  return {
    hours: s.hours ? c.hours : undefined,
    buildingCode: s.building ? c.buildingCode : undefined,
    systemCode: s.system ? c.systemCode : undefined,
  }
}

const NONE: ConfigSupport = { hours: false, building: false, system: false }
const ALL: ConfigSupport = { hours: true, building: true, system: true }
const SCOPE: ConfigSupport = { hours: false, building: true, system: true }

const def = (
  id: string, titleKey: MessageKey, component: ComponentType<WidgetProps>, supportsConfig: ConfigSupport, preview: PreviewKind,
  viewAllTo?: string, body: FrameBody = 'flush',
): WidgetDef => {
  const [minW, minH] = minSize(id)
  const [defaultW, defaultH] = preferredSize(id)
  return { titleKey, component, minW, minH, defaultW, defaultH, supportsConfig, viewAllTo, body, preview }
}

export const WIDGETS: Record<string, WidgetDef> = {
  overview: def('overview', 'builder.widget.overview', OverviewWidget, ALL, 'kpi', undefined, 'padded'),
  trends: def('trends', 'builder.widget.trends', TrendsWidget, ALL, 'chart', undefined, 'padded'),
  // Alerts: the endpoint takes system only. Incidents and freshness/gaps/liveness: system and building, no hours window.
  equipment_health: def('equipment_health', 'builder.widget.equipment_health', EquipmentWidget, ALL, 'table', '/equipment'),
  alerts: def('alerts', 'builder.widget.alerts', AlertsWidget, { hours: false, building: false, system: true }, 'table', '/alerts'),
  incidents: def('incidents', 'builder.widget.incidents', IncidentsWidget, SCOPE, 'table', '/incidents'),
  freshness: def('freshness', 'builder.widget.freshness', FreshnessWidget, SCOPE, 'table', '/freshness'),
  source_liveness: def('source_liveness', 'builder.widget.source_liveness', NotAvailableWidget, SCOPE, 'soon', '/freshness?tab=liveness', 'padded'),
  data_gaps: def('data_gaps', 'builder.widget.data_gaps', DataGapsWidget, SCOPE, 'table', '/freshness?tab=gaps'),
  // POST /chat takes building and hours; POST /analytics/execute takes building only.
  chat: def('chat', 'builder.widget.chat', ChatWidget, { hours: true, building: true, system: false }, 'chat', '/chat', 'fill'),
  analytics: def('analytics', 'builder.widget.analytics', NotAvailableWidget, { ...NONE, building: true }, 'soon', '/analytics', 'padded'),
}
