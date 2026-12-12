import type { AnalyticsResult } from '@/api/normalize'
import { formatNumber } from '@/lib/format'
import { t } from '@/lib/i18n'
import { displayHeader, utcStamp } from '@/lib/export'

/** Preview of the displayed result. Cells follow the column type; only the first `limit` rows are drawn. */
export function ResultTable({ result, limit }: { result: AnalyticsResult; limit: number }) {
  const rows = result.rows.length > limit ? result.rows.slice(0, limit) : result.rows
  return (
    <div className="max-h-[32rem] overflow-auto rounded-md border border-border">
      <table aria-label={t('analytics.results.table.label')} className="w-full border-separate border-spacing-0 text-[13px]">
        <thead>
          <tr>
            {result.columns.map((c) => (
              <th
                key={c.key}
                scope="col"
                className={`sticky top-0 border-b border-border bg-surface-2 px-3 py-2 font-medium ${c.type === 'number' ? 'text-end' : 'text-start'}`}
              >
                {displayHeader(c)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i}>
              {result.columns.map((c) => {
                const v = r[c.key] ?? null
                const cls = 'h-9 border-b border-border px-3'
                if (v === null) return <td key={c.key} className={cls}>–</td>
                if (c.type === 'number' && typeof v === 'number') return <td key={c.key} dir="ltr" className={`${cls} text-end`}>{formatNumber(v)}</td>
                if (c.type === 'datetime') return <td key={c.key} dir="ltr" className={`${cls} text-start`}>{utcStamp(String(v))}</td>
                return <td key={c.key} className={cls}>{String(v)}</td>
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
