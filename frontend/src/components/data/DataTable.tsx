import type { KeyboardEvent, ReactNode } from 'react'
import { cn } from '@/lib/utils'
import { SeverityRail } from '@/components/ui/SeverityRail'
import type { Severity } from '@/api/normalize'

export interface Column<T> {
  key: string
  header: string
  cell: (row: T) => ReactNode
  className?: string
}

interface Props<T> {
  label: string
  columns: Column<T>[]
  rows: T[]
  rowKey: (row: T) => number | string
  rowSeverity: (row: T) => Severity
  rowLabel: (row: T) => string
  onRowOpen: (row: T) => void
  selectedKey?: number | string
  compact?: boolean
  /** Dim the table while a new page is loading. */
  busy?: boolean
}

/** Presentational table: sticky header, severity rail per row, keyboard-openable rows. */
export function DataTable<T>({
  label, columns, rows, rowKey, rowSeverity, rowLabel, onRowOpen, selectedKey, compact, busy,
}: Props<T>) {
  const onKey = (e: KeyboardEvent, row: T) => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault()
      onRowOpen(row)
    }
  }
  return (
    <div className={cn('max-h-[65dvh] overflow-auto', busy && 'opacity-60 transition-opacity')} aria-busy={busy}>
      <table aria-label={label} className="w-full border-separate border-spacing-0 text-sm">
        <thead>
          <tr>
            {columns.map((c, i) => (
              <th
                key={c.key}
                scope="col"
                className={cn(
                  'sticky top-0 z-10 h-9 border-b border-border bg-surface-2 px-3 text-start text-xs font-medium text-muted',
                  i === 0 && 'ps-4',
                  c.className,
                )}
              >
                {c.header}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => {
            const k = rowKey(row)
            return (
              <tr
                key={k}
                tabIndex={0}
                aria-label={rowLabel(row)}
                aria-selected={selectedKey === k}
                onClick={() => onRowOpen(row)}
                onKeyDown={(e) => onKey(e, row)}
                className={cn(
                  'group cursor-pointer hover:bg-surface-2 focus-visible:bg-surface-2 focus-visible:outline-offset-[-2px]',
                  selectedKey === k && 'bg-surface-2',
                )}
              >
                {columns.map((c, i) => (
                  <td
                    key={c.key}
                    className={cn(
                      'relative whitespace-nowrap border-b border-border px-3 tabular-nums',
                      compact ? 'h-7' : 'h-9',
                      i === 0 && 'ps-4',
                      c.className,
                    )}
                  >
                    {i === 0 && <SeverityRail severity={rowSeverity(row)} />}
                    {c.cell(row)}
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
