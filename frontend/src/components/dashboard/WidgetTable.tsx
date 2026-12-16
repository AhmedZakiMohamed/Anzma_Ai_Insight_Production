import { useMemo, type MouseEvent, type ReactNode } from 'react'
import { cn } from '@/lib/utils'
import { DataTable, type Column } from '@/components/data/DataTable'
import { EmptyState, ErrorState, ForbiddenState, TableSkeleton } from '@/components/states'
import { isForbidden } from '@/api/errors'
import type { AlertSeverity } from '@/api/normalize'
import { formatNumber } from '@/lib/format'
import { tf } from '@/lib/i18n'

interface Props<T> {
  label: string
  columns: Column<T>[]
  rows: T[]
  /** Rows the source holds in total; when larger than `rows` a "Showing n of m" line appears. */
  total: number
  rowKey: (row: T) => number | string
  rowSeverity?: (row: T) => AlertSeverity
  rowRail?: (row: T) => string | undefined
  onRowOpen: (row: T) => void
  pending: boolean
  error: Error | null
  hasData: boolean
  busy?: boolean
  empty: { title: string; body: string; action?: ReactNode }
  onRetry: () => void
}

// Fixed table layout: the main column(s) share what the fixed-width columns leave, and every cell truncates with an ellipsis.
// Lower-priority columns drop out by the width of the widget (container queries), so the table never scrolls sideways.
const FIRST_PX = 128
const COL_PX = 112
const FLEX_MIN_PX = 112
/** Container widths (Tailwind `@sm` ... `@4xl`) with the class that hides a column below each. Literal strings so Tailwind generates them. */
const HIDE_BELOW: [number, string][] = [
  [384, '@max-sm:hidden'], [448, '@max-md:hidden'], [512, '@max-lg:hidden'], [576, '@max-xl:hidden'],
  [672, '@max-2xl:hidden'], [768, '@max-3xl:hidden'], [896, '@max-4xl:hidden'],
]
const TIER = { md: 1, lg: 2 } as const

const isFlexible = <T,>(c: Column<T>) => !!c.primary || !!c.className?.includes('w-full')
const stripSizing = (cls?: string) => cls?.split(' ').filter((x) => !/^(w-full|max-w-|min-w-)/.test(x)).join(' ')

/**
 * Per-column classes: fixed width (or flexible), and the container width below which the column hides. Columns appear in priority
 * order (no `hideBelow`, then md, then lg); each one's threshold is the width needed for it and everything before it.
 */
function columnsFor<T>(columns: Column<T>[]): Column<T>[] {
  const flex = columns.filter(isFlexible).length
  const order = columns.map((_, i) => i).filter((i) => i > 0 && !isFlexible(columns[i]))
    .sort((a, b) => (TIER[columns[a].hideBelow as keyof typeof TIER] ?? 0) - (TIER[columns[b].hideBelow as keyof typeof TIER] ?? 0) || a - b)
  const hide = new Map<number, string>()
  let need = (isFlexible(columns[0]) ? 0 : FIRST_PX) + flex * FLEX_MIN_PX
  for (const i of order) {
    need += COL_PX
    hide.set(i, (HIDE_BELOW.find(([px]) => px >= need) ?? HIDE_BELOW[HIDE_BELOW.length - 1])[1])
  }
  return columns.map((c, i) => ({
    ...c,
    hideBelow: undefined,
    className: cn(stripSizing(c.className), isFlexible(c) ? '' : i === 0 ? 'w-32' : 'w-28', hide.get(i)),
  }))
}

/** A truncated cell gets its full text as a tooltip the first time the pointer reaches it. */
function titleIfTruncated(e: MouseEvent) {
  const td = (e.target as HTMLElement).closest('td')
  if (td && !td.title && td.scrollWidth > td.clientWidth + 1) td.title = td.textContent ?? ''
}

/** Compact table for a dashboard widget: loading, error, forbidden and empty all stay inside the widget. Rows open on the full screen. */
export function WidgetTable<T>({ label, columns, rows, total, rowKey, rowSeverity, rowRail, onRowOpen, pending, error, hasData, busy, empty, onRetry }: Props<T>) {
  const responsive = useMemo(() => columnsFor(columns), [columns])
  if (pending) return <TableSkeleton rows={5} columns={Math.min(columns.length, 5)} />
  if (error && !hasData) {
    return <div className="p-3">{isForbidden(error) ? <ForbiddenState bare message={error.message} /> : <ErrorState bare error={error} onRetry={onRetry} />}</div>
  }
  if (rows.length === 0) return <div className="p-3"><EmptyState bare title={empty.title} body={empty.body} action={empty.action} /></div>
  return (
    <div className="@container [&_table]:table-fixed [&_td]:overflow-hidden [&_td]:text-ellipsis [&_th]:overflow-hidden [&_th]:text-ellipsis [&_th]:whitespace-nowrap" onMouseOver={titleIfTruncated}>
      {error && <div className="border-b border-border p-2"><ErrorState bare error={error} onRetry={onRetry} /></div>}
      <DataTable label={label} columns={responsive} rows={rows} rowKey={rowKey} rowSeverity={rowSeverity} rowRail={rowRail} onRowOpen={onRowOpen} compact busy={busy} />
      {total > rows.length && (
        <p className="border-t border-border px-4 py-2 text-xs text-muted">
          {tf('builder.table.showing', { n: formatNumber(rows.length), total: formatNumber(total) })}
        </p>
      )}
    </div>
  )
}
