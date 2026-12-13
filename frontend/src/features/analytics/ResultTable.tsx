import { ArrowDown, ArrowUp, ArrowUpDown } from 'lucide-react'
import { useMemo, useState } from 'react'
import { evidenceRefs, type AnalyticsColumn, type AnalyticsResult } from '@/api/normalize'
import { columnLabel } from '@/lib/export'
import { formatNumber } from '@/lib/format'
import { t, tf } from '@/lib/i18n'
import { EvidenceCell } from './EvidenceCell'

type Sort = { key: string; dir: 'asc' | 'desc' } | null

function sortValue(v: unknown, type: AnalyticsColumn['type']): number | string | null {
  if (v === null || v === undefined || v === '') return null
  if (type === 'array') return evidenceRefs(v).length
  if (type === 'integer' && typeof v === 'number') return v
  if (type === 'datetime') {
    const ms = Date.parse(String(v))
    return Number.isNaN(ms) ? String(v) : ms
  }
  return String(v)
}

function compare(a: number | string | null, b: number | string | null): number {
  if (a === null || b === null) return a === b ? 0 : a === null ? 1 : -1 // empty cells always last
  if (typeof a === 'number' && typeof b === 'number') return a - b
  return String(a).localeCompare(String(b), undefined, { numeric: true })
}

function Cell({ col, value, tz }: { col: AnalyticsColumn; value: unknown; tz?: string }) {
  const cls = 'h-9 border-b border-border px-3'
  if (col.type === 'array') return <td className={cls}><EvidenceCell value={value} /></td>
  if (value === null || value === undefined || value === '') return <td className={cls}>–</td>
  if (col.type === 'integer' && typeof value === 'number') return <td dir="ltr" className={`${cls} text-end tabular-nums`}>{formatNumber(value)}</td>
  if (col.type === 'datetime') {
    return (
      <td dir="ltr" className={`${cls} text-start tabular-nums`} title={tz || undefined}>
        {String(value)}
      </td>
    )
  }
  return <td className={cls}>{typeof value === 'object' ? '–' : String(value)}</td>
}

/** Driven by `columns`; cells by column type. Client-side sort by clicking (or pressing Enter/Space on) a header. */
export function ResultTable({ result, caption }: { result: AnalyticsResult; caption: string }) {
  const [sort, setSort] = useState<Sort>(null)
  const types = useMemo(() => new Map(result.columns.map((c) => [c.key, c.type])), [result.columns])
  const rows = useMemo(() => {
    if (!sort) return result.rows
    const type = types.get(sort.key) ?? 'string'
    const sign = sort.dir === 'asc' ? 1 : -1
    return [...result.rows].sort((x, y) => {
      const a = sortValue(x[sort.key], type)
      const b = sortValue(y[sort.key], type)
      return a === null || b === null ? compare(a, b) : sign * compare(a, b)
    })
  }, [result.rows, sort, types])
  const hasTz = types.has('timezone')

  const toggle = (key: string) =>
    setSort((s) => (s?.key !== key ? { key, dir: 'asc' } : s.dir === 'asc' ? { key, dir: 'desc' } : null))

  return (
    <div className="max-h-[32rem] overflow-auto rounded-md border border-border">
      <table className="w-full border-separate border-spacing-0 text-[13px]">
        <caption className="sr-only">{caption}</caption>
        <thead>
          <tr>
            {result.columns.map((c) => {
              const active = sort?.key === c.key
              const end = c.type === 'integer'
              const state = active ? t(sort.dir === 'asc' ? 'analytics.table.sorted.asc' : 'analytics.table.sorted.desc') : ''
              const Icon = !active ? ArrowUpDown : sort.dir === 'asc' ? ArrowUp : ArrowDown
              return (
                <th
                  key={c.key}
                  scope="col"
                  aria-sort={active ? (sort.dir === 'asc' ? 'ascending' : 'descending') : undefined}
                  className={`sticky top-0 border-b border-border bg-surface-2 px-1 py-1 font-medium ${end ? 'text-end' : 'text-start'}`}
                >
                  <button
                    type="button"
                    onClick={() => toggle(c.key)}
                    aria-label={`${tf('analytics.table.sort', { column: columnLabel(c.key) })}${state ? `, ${state}` : ''}`}
                    className="inline-flex items-center gap-1 rounded-sm px-2 py-1 font-medium hover:bg-border focus-visible:outline-2 focus-visible:outline-offset-0"
                  >
                    {columnLabel(c.key)}
                    <Icon className={`size-3 ${active ? '' : 'text-muted'}`} aria-hidden />
                  </button>
                </th>
              )
            })}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i}>
              {result.columns.map((c) => (
                <Cell key={c.key} col={c} value={r[c.key]} tz={hasTz && c.type === 'datetime' ? String(r.timezone ?? '') : undefined} />
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
