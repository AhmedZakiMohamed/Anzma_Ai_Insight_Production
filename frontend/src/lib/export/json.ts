import type { ExportDocument } from './types'

/** Pretty-printed { meta, columns, rows }. Timestamps stay ISO 8601 UTC as received. */
export function writeJson(doc: ExportDocument): Blob {
  const body = { meta: doc.meta, columns: doc.columns, rows: doc.rows }
  return new Blob([JSON.stringify(body, null, 2)], { type: 'application/json' })
}
