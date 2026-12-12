import { t } from '@/lib/i18n'
import { displayHeader, metaEntries, utcStamp } from './format'
import type { ExportCell, ExportDocument } from './types'

const WIDTH_SAMPLE = 1000

/** Longest rendered value per column (header included), clamped to a readable width. */
function widths(doc: ExportDocument, texts: (string | number | null)[][]): { width: number }[] {
  return doc.columns.map((c, i) => {
    let max = displayHeader(c).length
    for (const r of texts.slice(0, WIDTH_SAMPLE)) max = Math.max(max, String(r[i] ?? '').length)
    return { width: Math.min(60, Math.max(10, max + 2)) }
  })
}

/**
 * Write-only .xlsx (write-excel-file, loaded on demand so it stays out of the main bundle).
 * Every text value is an explicit String cell, never a formula; numbers are Number cells; timestamps are UTC text.
 */
export async function writeXlsx(doc: ExportDocument): Promise<Blob> {
  const { default: writeXlsxFile } = await import('write-excel-file/browser')
  const text = (value: string, bold = false) => ({ value, type: String, ...(bold ? { fontWeight: 'bold' as const } : {}) })

  const shown = doc.rows.map((r) =>
    doc.columns.map((c): ExportCell => {
      const v = r[c.key] ?? null
      return c.type === 'datetime' && typeof v === 'string' ? utcStamp(v) : v
    }),
  )
  const header = doc.columns.map((c) => text(displayHeader(c), true))
  const body = shown.map((r) =>
    r.map((v, i) => {
      if (v === null) return null
      if (typeof v === 'number') return Number.isFinite(v) ? { value: v, type: Number } : null
      return doc.columns[i].type === 'number' ? text(v) : text(String(v))
    }),
  )
  const details = metaEntries(doc).map(([k, v]) => [text(k, true), text(v)])

  const blob: Blob = await writeXlsxFile([
    { sheet: t('export.sheet.report'), data: [header, ...body], columns: widths(doc, shown), stickyRowsCount: 1 },
    { sheet: t('export.sheet.details'), data: details, columns: [{ width: 28 }, { width: 80 }] },
  ]).toBlob()
  return blob
}
