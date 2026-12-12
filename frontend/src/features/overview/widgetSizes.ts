// TODO: read minimum and preferred sizes from the backend catalog once GET /widgets provides them. Until then they live here only.
type Size = [w: number, h: number]

/** Smallest size each widget may be shrunk to in customize mode. Unknown widget ids may shrink to 1x1. */
export const MIN_SIZE: Record<string, Size> = {
  overview: [4, 3],
  trends: [4, 3],
  equipment_health: [3, 3],
  alerts: [3, 3],
  incidents: [3, 3],
  freshness: [3, 3],
  source_liveness: [3, 3],
  data_gaps: [3, 3],
  chat: [3, 4],
  analytics: [3, 3],
}

/** Size used by the mock role default and when a widget is added. The real role default is 6x4 for every widget. */
export const PREFERRED_SIZE: Record<string, Size> = { overview: [6, 6], trends: [6, 6] }
export const DEFAULT_SIZE: Size = [6, 4]

export const minSize = (id: string): Size => MIN_SIZE[id] ?? [1, 1]
export const preferredSize = (id: string): Size => PREFERRED_SIZE[id] ?? DEFAULT_SIZE
