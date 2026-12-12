import { Skeleton } from '@/components/ui/skeleton'
import { cn } from '@/lib/utils'

export type BarTone = 'critical' | 'warning' | 'info' | 'ok' | 'primary'
const TONE: Record<BarTone, string> = {
  critical: 'bg-critical',
  warning: 'bg-warning',
  info: 'bg-info',
  ok: 'bg-ok',
  primary: 'bg-primary',
}

export interface BarRow {
  key: string | number
  label: string
  hint?: string
  segments: { value: number; tone: BarTone }[]
  /** Text equivalent of the bar, so color is never the only cue. */
  summary: string
}

const ROW = 'grid min-h-9 grid-cols-[minmax(0,10rem)_1fr_minmax(0,8rem)] items-center gap-3 py-1.5'

/** Blank rows with the BarList column layout. */
export function BarListSkeleton({ rows = 5 }: { rows?: number }) {
  return (
    <div className="divide-y divide-border">
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className={ROW}>
          <Skeleton className="h-4 w-28" />
          <Skeleton className="h-2 w-full" />
          <Skeleton className="ms-auto h-3 w-16" />
        </div>
      ))}
    </div>
  )
}

/** Horizontal bars on a shared scale; rows are expected in display order. */
export function BarList({ rows, label }: { rows: BarRow[]; label: string }) {
  const max = Math.max(1, ...rows.map((r) => r.segments.reduce((n, s) => n + s.value, 0)))
  return (
    <ul aria-label={label} className="divide-y divide-border">
      {rows.map((r) => (
        <li key={r.key} className={ROW}>
          <div className="min-w-0">
            <p className="truncate text-sm">{r.label}</p>
            {r.hint && <p className="truncate text-xs text-muted">{r.hint}</p>}
          </div>
          <div role="img" aria-label={r.summary} className="flex h-2 overflow-hidden rounded-sm bg-surface-2">
            {r.segments.filter((s) => s.value > 0).map((s, i) => (
              <span key={i} className={cn('h-full', TONE[s.tone])} style={{ width: `${(s.value / max) * 100}%` }} />
            ))}
          </div>
          <p className="truncate text-end text-xs text-muted tabular-nums">{r.summary}</p>
        </li>
      ))}
    </ul>
  )
}
