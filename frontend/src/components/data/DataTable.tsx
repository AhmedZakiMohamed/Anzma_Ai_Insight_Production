import { ArrowDown, ArrowUp, ArrowUpDown } from 'lucide-react'
import type { ReactNode } from 'react'
import { cn } from '@/lib/utils'
import { SeverityRail } from '@/components/ui/SeverityRail'
import type { AlertSeverity } from '@/api/normalize'

export interface Column<T> {
  key: string
  header: string
  cell: (row: T) => ReactNode
  className?: string
  /** Wraps the cell in a button that opens the row; one per table is the keyboard and screen-reader entry point. */
  primary?: boolean
  /** Hides the column below this breakpoint. Only for data that is also reachable elsewhere (e.g. the drawer). */
  hideBelow?: 'md' | 'lg'
  /** Makes the header a sort button with aria-sort. `direction` is null when this column is not the sort key. */
  sort?: { direction: 'asc' | 'desc' | null; onSort: () => void }
}

const SORT_ARIA = { asc: 'ascending', desc: 'descending', none: 'none' } as const

function SortButton({ header, sort }: { header: string; sort: NonNullable<Column<unknown>['sort']> }) {
  const Icon = sort.direction === 'asc' ? ArrowUp : sort.direction === 'desc' ? ArrowDown : ArrowUpDown
  return (
    <button
      type="button"
      onClick={sort.onSort}
      className={cn(
        'inline-flex items-center gap-1 rounded-sm hover:text-text focus-visible:outline-offset-2',
        sort.direction && 'text-text',
      )}
    >
      {header}
      <Icon className={cn('size-3', !sort.direction && 'opacity-50')} aria-hidden />
    </button>
  )
}

const HIDE = { md: 'max-md:hidden', lg: 'max-lg:hidden' } as const

interface Props<T> {
  label: string
  columns: Column<T>[]
  rows: T[]
  rowKey: (row: T) => number | string
  rowSeverity?: (row: T) => AlertSeverity
  /** Token class for the rail (e.g. `bg-warning`) when the row encodes health rather than severity. Wins over rowSeverity; undefined draws no rail. */
  rowRail?: (row: T) => string | undefined
  onRowOpen: (row: T) => void
  selectedKey?: number | string
  compact?: boolean
  /** Dim the table while a new page is loading. */
  busy?: boolean
  /** Keys of rows to flash briefly (live arrivals). */
  highlightKeys?: ReadonlySet<number | string>
}

/** Presentational table: sticky header, severity rail per row, keyboard-openable rows. */
export function DataTable<T>({
  label, columns, rows, rowKey, rowSeverity, rowRail, onRowOpen, selectedKey, compact, busy, highlightKeys,
}: Props<T>) {
  return (
    <div className={cn(busy && 'opacity-60 transition-opacity')} aria-busy={busy}>
      <table aria-label={label} className="w-full border-separate border-spacing-0 text-[13px]">
        <thead>
          <tr>
            {columns.map((c, i) => (
              <th
                key={c.key}
                scope="col"
                aria-sort={c.sort ? SORT_ARIA[c.sort.direction ?? 'none'] : undefined}
                className={cn(
                  'sticky top-0 z-10 h-9 border-b border-border bg-surface-2 px-3 text-start text-xs font-medium text-muted',
                  i === 0 && 'ps-4',
                  c.hideBelow && HIDE[c.hideBelow],
                  c.className,
                )}
              >
                {c.sort ? <SortButton header={c.header} sort={c.sort} /> : c.header}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => {
            const k = rowKey(row)
            const rail = rowRail?.(row)
            return (
              <tr
                key={k}
                data-row-key={k}
                aria-current={selectedKey === k || undefined}
                onClick={() => onRowOpen(row)}
                className={cn(
                  'group cursor-pointer hover:bg-surface-2 focus-within:bg-surface-2',
                  selectedKey === k && 'bg-primary/15 hover:bg-primary/20',
                  highlightKeys?.has(k) && 'row-new',
                )}
              >
                {columns.map((c, i) => (
                  <td
                    key={c.key}
                    className={cn(
                      'relative whitespace-nowrap border-b border-border px-3 tabular-nums',
                      compact ? 'h-7' : 'h-9',
                      i === 0 && 'ps-4',
                      c.hideBelow && HIDE[c.hideBelow],
                      c.className,
                    )}
                  >
                    {i === 0 && rail && (
                      <span aria-hidden className={cn('absolute inset-y-0 start-0 w-[3px]', rail)} />
                    )}
                    {i === 0 && !rowRail && rowSeverity && <SeverityRail severity={rowSeverity(row)} />}
                    {i === 0 && selectedKey === k && (
                      // Selection marker, set 3px in from the severity rail so the two never merge.
                      <span aria-hidden className="absolute inset-y-0 start-[3px] w-0.5 bg-primary" />
                    )}
                    {c.primary ? (
                      <button
                        type="button"
                        onClick={(e) => { e.stopPropagation(); onRowOpen(row) }}
                        className="block w-full truncate rounded-sm text-start focus-visible:outline-offset-2"
                      >
                        {c.cell(row)}
                      </button>
                    ) : (
                      c.cell(row)
                    )}
                  </td>
                ))}
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}
