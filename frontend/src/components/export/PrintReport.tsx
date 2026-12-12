import { displayHeader, metaEntries, utcStamp } from '@/lib/export'
import type { ExportDocument } from '@/lib/export'
import { formatNumber } from '@/lib/format'

/** Print-only view (styles in globals.css, `.print-root`): title, meta block and the full table. Mounted only while printing. */
export function PrintReport({ doc }: { doc: ExportDocument }) {
  return (
    <div className="print-root">
      <h1>{doc.title}</h1>
      <dl>
        {metaEntries(doc).map(([k, v], i) => (
          <div key={i}>
            <dt>{k}</dt>
            <dd>{v}</dd>
          </div>
        ))}
      </dl>
      <table>
        <thead>
          <tr>
            {doc.columns.map((c) => (
              <th key={c.key} scope="col" className={c.type === 'number' ? 'num' : undefined}>{displayHeader(c)}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {doc.rows.map((r, i) => (
            <tr key={i}>
              {doc.columns.map((c) => {
                const v = r[c.key] ?? null
                if (v === null) return <td key={c.key}>–</td>
                if (c.type === 'number' && typeof v === 'number') return <td key={c.key} className="num" dir="ltr">{formatNumber(v)}</td>
                if (c.type === 'datetime') return <td key={c.key} dir="ltr">{utcStamp(String(v))}</td>
                return <td key={c.key}>{String(v)}</td>
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
