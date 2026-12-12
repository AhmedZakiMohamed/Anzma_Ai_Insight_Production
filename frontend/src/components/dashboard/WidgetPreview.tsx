import type { ReactNode } from 'react'

export type PreviewKind = 'kpi' | 'chart' | 'table' | 'chat' | 'soon'

const bar = 'rounded-sm bg-surface-2'

const PREVIEWS: Record<PreviewKind, ReactNode> = {
  kpi: (
    <div className="space-y-2">
      <div className="grid grid-cols-4 gap-2">{[0, 1, 2, 3].map((i) => <div key={i} className={`${bar} h-10`} />)}</div>
      <div className={`${bar} h-5`} />
      <div className={`${bar} h-5 w-2/3`} />
    </div>
  ),
  chart: (
    <div className="flex h-full min-h-10 items-end gap-1">
      {['h-1/3', 'h-1/2', 'h-2/3', 'h-1/2', 'h-5/6', 'h-2/3', 'h-1/3', 'h-1/2'].map((h, i) => <div key={i} className={`${bar} ${h} flex-1`} />)}
    </div>
  ),
  table: (
    <div className="space-y-1.5">
      <div className="h-4 rounded-sm bg-border" />
      {[0, 1, 2, 3, 4].map((i) => <div key={i} className={`${bar} h-4`} />)}
    </div>
  ),
  chat: (
    <div className="space-y-2">
      <div className={`${bar} h-6 w-1/2`} />
      <div className={`${bar} ms-auto h-8 w-2/3`} />
      <div className="h-7 rounded-sm border border-border" />
    </div>
  ),
  soon: <div className="h-full min-h-10 rounded-sm border border-dashed border-border-strong" />,
}

/** Lightweight stand-in for a widget in edit mode: no data, no requests, not focusable, hidden from assistive tech. */
export function WidgetPreview({ kind }: { kind: PreviewKind }) {
  return <div aria-hidden inert className="min-h-0 flex-1 overflow-hidden">{PREVIEWS[kind]}</div>
}
