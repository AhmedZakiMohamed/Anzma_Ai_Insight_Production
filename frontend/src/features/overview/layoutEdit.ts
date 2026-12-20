import type { LayoutFilters, LayoutWidget, WidgetConfig } from '@/api/normalize'

// Mirrors the server rules (12 columns, x+w <= 12, no overlap, y <= 1000, h <= 20, <= 50 widgets). The server validates too.
export const GRID = 12
export const MAX_Y = 1000
export const MAX_H = 20
export const MAX_WIDGETS = 50

export type Block =
  | { kind: 'bounds' }
  | { kind: 'overlap'; otherId: string }
  | { kind: 'min' | 'max'; dim: 'w' | 'h'; n: number }
/** `swapped` names the widget that traded places with the moved one. */
export type Edit = { ok: true; widgets: LayoutWidget[]; swapped?: string } | { ok: false; block: Block }

const hit = (a: LayoutWidget, b: LayoutWidget) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h
const inGrid = (w: LayoutWidget) => w.x >= 0 && w.y >= 0 && w.y <= MAX_Y && w.w >= 1 && w.h >= 1 && w.h <= MAX_H && w.x + w.w <= GRID

function put(widgets: LayoutWidget[], next: LayoutWidget): Edit {
  if (!inGrid(next)) return { ok: false, block: { kind: 'bounds' } }
  const other = widgets.find((w) => w.instanceId !== next.instanceId && hit(w, next))
  if (other) return { ok: false, block: { kind: 'overlap', otherId: other.instanceId } }
  return { ok: true, widgets: widgets.map((w) => (w.instanceId === next.instanceId ? next : w)) }
}

/**
 * One step. Free space: move. Overlapping exactly one widget of the same size that is aligned in the move's axis
 * (same rows for left/right, same columns for up/down): swap the two. Anything else that overlaps is rejected.
 */
export function moveBy(widgets: LayoutWidget[], id: string, dx: number, dy: number): Edit {
  const w = widgets.find((x) => x.instanceId === id)
  if (!w) return { ok: true, widgets }
  const next = { ...w, x: w.x + dx, y: w.y + dy }
  if (!inGrid(next)) return { ok: false, block: { kind: 'bounds' } }
  const hits = widgets.filter((o) => o.instanceId !== id && hit(o, next))
  if (hits.length === 0) return { ok: true, widgets: widgets.map((o) => (o.instanceId === id ? next : o)) }
  const [o] = hits
  const aligned = dx !== 0 ? o.y === w.y && o.h === w.h : o.x === w.x && o.w === w.w
  if (hits.length === 1 && o.w === w.w && o.h === w.h && aligned) {
    return {
      ok: true,
      swapped: o.instanceId,
      widgets: widgets.map((x) => (x.instanceId === id ? { ...x, x: o.x, y: o.y } : x.instanceId === o.instanceId ? { ...x, x: w.x, y: w.y } : x)),
    }
  }
  return { ok: false, block: { kind: 'overlap', otherId: o.instanceId } }
}

export function resizeBy(widgets: LayoutWidget[], id: string, dw: number, dh: number, min: { w: number; h: number }): Edit {
  const w = widgets.find((x) => x.instanceId === id)
  if (!w) return { ok: true, widgets }
  const nw = w.w + dw
  const nh = w.h + dh
  if (nw < min.w) return { ok: false, block: { kind: 'min', dim: 'w', n: min.w } }
  if (nh < min.h) return { ok: false, block: { kind: 'min', dim: 'h', n: min.h } }
  if (nw > GRID - w.x) return { ok: false, block: { kind: 'max', dim: 'w', n: GRID - w.x } }
  if (nh > MAX_H) return { ok: false, block: { kind: 'max', dim: 'h', n: MAX_H } }
  return put(widgets, { ...w, w: nw, h: nh })
}

/** First free slot, scanning rows top to bottom and columns start to end. */
export function firstFreeSlot(widgets: LayoutWidget[], w: number, h: number): { x: number; y: number } | null {
  for (let y = 0; y <= MAX_Y; y++) {
    for (let x = 0; x + w <= GRID; x++) {
      const probe = { instanceId: '', type: '', x, y, w, h, config: {} }
      if (!widgets.some((o) => hit(o, probe))) return { x, y }
    }
  }
  return null
}

export const removeWidget = (widgets: LayoutWidget[], id: string) => widgets.filter((w) => w.instanceId !== id)
export const setConfig = (widgets: LayoutWidget[], id: string, config: WidgetConfig) =>
  widgets.map((w) => (w.instanceId === id ? { ...w, config } : w))

const key = (w: LayoutWidget) =>
  JSON.stringify([w.instanceId, w.type, w.x, w.y, w.w, w.h, w.config.buildingCode ?? null, w.config.systemCode ?? null, w.config.hours ?? null, w.config.title ?? null])
/** Same widgets in the same places with the same settings, whatever the order. */
export const sameWidgets = (a: LayoutWidget[], b: LayoutWidget[]) =>
  a.length === b.length && [...a].map(key).sort().join('|') === [...b].map(key).sort().join('|')

/** Same saved filters (an absent key and an empty one are the same). */
export const sameFilters = (a: LayoutFilters, b: LayoutFilters) =>
  (a.hours ?? null) === (b.hours ?? null) && (a.buildingCode ?? null) === (b.buildingCode ?? null) && (a.systemCode ?? null) === (b.systemCode ?? null)

/** Widget types that may be placed only once (the server enforces the same list): Overview drives the health band, the Assistant is one conversation. */
export const SINGLE_INSTANCE_TYPES: readonly string[] = ['overview', 'chat']

/** A new instance id: the type plus a short random suffix. Unique within a layout (checked), valid for the server (letters, digits, - _; at most 64). */
export function newInstanceId(type: string, taken: Iterable<string>): string {
  const used = new Set(taken)
  for (;;) {
    const id = `${type}-${Math.random().toString(36).slice(2, 8)}`
    if (!used.has(id)) return id
  }
}

const reading = (a: LayoutWidget, b: LayoutWidget) => a.y - b.y || a.x - b.x

/**
 * Sanitized copy of a stored layout, used for rendering AND as the starting point (and saved result) of customize mode.
 * A widget that sticks out of the 12 columns is pulled back inside; one that would overlap an earlier widget (reading order)
 * moves down below it. A valid layout comes back unchanged apart from order.
 */
export function safeLayout(widgets: LayoutWidget[]): LayoutWidget[] {
  const placed: LayoutWidget[] = []
  for (const raw of [...widgets].sort(reading)) {
    const w = Math.min(Math.max(raw.w, 1), GRID)
    const next = { ...raw, w, h: Math.max(raw.h, 1), x: Math.min(Math.max(raw.x, 0), GRID - w), y: Math.max(raw.y, 0) }
    let blocker = placed.find((o) => hit(o, next))
    while (blocker) {
      next.y = blocker.y + blocker.h
      blocker = placed.find((o) => hit(o, next))
    }
    placed.push(next)
  }
  return placed
}
