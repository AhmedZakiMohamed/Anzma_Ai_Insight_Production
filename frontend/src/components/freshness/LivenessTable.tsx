import type { LivenessRow } from '@/api/normalize'
import { SafeValue } from '@/components/ui/SafeValue'
import { t } from '@/lib/i18n'

/** Keys that could carry a credential or a link are never drawn, at any depth. */
const SENSITIVE = /token|secret|passw|credential|authorization|api[-_]?key|cookie|url|link|href/i

function clean(v: unknown, depth = 0): unknown {
  if (Array.isArray(v)) return depth > 4 ? null : v.map((x) => clean(x, depth + 1))
  if (v && typeof v === 'object') {
    if (depth > 4) return null
    return Object.fromEntries(Object.entries(v).filter(([k]) => !SENSITIVE.test(k)).map(([k, x]) => [k, clean(x, depth + 1)]))
  }
  return v
}

/** Column keys in order of first appearance across the rows. */
const livenessKeys = (rows: LivenessRow[]) => {
  const seen = new Set<string>()
  for (const r of rows) for (const k of Object.keys(r)) if (!SENSITIVE.test(k)) seen.add(k)
  return [...seen]
}

/**
 * Read-only table drawn from the keys the service actually sent: no column, label or format is assumed
 * (the item shape has never been sampled). Headers are the keys as received; objects go through SafeValue.
 */
export function LivenessTable({ rows, offset }: { rows: LivenessRow[]; offset: number }) {
  const keys = livenessKeys(rows)
  return (
    <div className="overflow-x-auto">
      <table aria-label={t('liveness.table.label')} className="w-full border-separate border-spacing-0 text-[13px]">
        <thead>
          <tr>
            {keys.map((k, i) => (
              <th key={k} scope="col" className={`h-9 whitespace-nowrap border-b border-border bg-surface-2 px-3 text-start text-xs font-medium text-muted ${i === 0 ? 'ps-4' : ''}`} dir="ltr">
                {k}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, n) => (
            <tr key={offset + n}>
              {keys.map((k, i) => (
                <td key={k} className={`max-w-72 border-b border-border px-3 py-2 align-top tabular-nums ${i === 0 ? 'ps-4' : ''}`}>
                  <span className="block truncate" title={typeof r[k] === 'string' ? r[k] : undefined}><SafeValue value={clean(r[k])} /></span>
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
