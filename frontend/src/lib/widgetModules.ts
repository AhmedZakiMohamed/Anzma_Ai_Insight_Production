import type { ModuleId } from './modules'

/** Module that owns each dashboard widget. Widgets not listed (overview, trends) are always on. */
export const WIDGET_MODULE: Readonly<Record<string, ModuleId | undefined>> = {
  alerts: 'alerts',
  incidents: 'incidents',
  equipment_health: 'equipment',
  freshness: 'freshness',
  source_liveness: 'freshness',
  data_gaps: 'freshness',
  chat: 'chat',
  analytics: 'analytics',
}

/** Module that owns a screen path such as `/alerts?alert=3`; undefined for always-on screens. */
const ROUTE_MODULE: ReadonlyArray<readonly [string, ModuleId]> = [
  ['/alerts', 'alerts'],
  ['/incidents', 'incidents'],
  ['/equipment', 'equipment'],
  ['/freshness', 'freshness'],
  ['/analytics', 'analytics'],
  ['/chat', 'chat'],
]

export function routeModule(to: string): ModuleId | undefined {
  const path = to.split(/[?#]/)[0]
  return ROUTE_MODULE.find(([p]) => path === p || path.startsWith(`${p}/`))?.[1]
}
