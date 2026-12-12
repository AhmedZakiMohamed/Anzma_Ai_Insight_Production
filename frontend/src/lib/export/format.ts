import { t, tf } from '@/lib/i18n'
import type { ExportColumn, ExportDocument } from './types'

const pad = (n: number) => String(n).padStart(2, '0')

/** `yyyy-mm-dd hh:mm:ss` in UTC; the unit is stated in the column header, not per cell. Unparseable input is returned as is. */
export function utcStamp(iso: string): string {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())} ${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}:${pad(d.getUTCSeconds())}`
}

/** Column header for human-readable outputs (Excel, print): timestamp columns say they are UTC. */
export function displayHeader(c: ExportColumn): string {
  return c.type === 'datetime' ? tf('export.col.utc', { header: c.header }) : c.header
}

/** Key/value rows for the meta block (Excel "Details" sheet and the print header). Lists expand to one row per item. */
export function metaEntries(doc: ExportDocument): [string, string][] {
  const m = doc.meta
  const out: [string, string][] = [
    [t('export.meta.report'), m.reportName],
    ...m.filters.map((f): [string, string] => [f.label, f.value]),
    [t('export.meta.window'), tf('export.window', { start: m.windowStart, end: m.windowEnd })],
    [t('export.meta.asOf'), utcStamp(m.asOf)],
    [t('export.meta.generated'), utcStamp(m.generatedAt)],
  ]
  if (m.calculationVersion) out.push([t('export.meta.version'), m.calculationVersion])
  if (m.resultId) out.push([t('export.meta.resultId'), m.resultId])
  out.push([t('export.meta.rows'), String(m.includedRows)])
  if (m.includedRows < m.totalRows) out.push([t('export.meta.omitted'), tf('export.truncated', { total: m.totalRows, included: m.includedRows })])
  for (const l of m.limitations) out.push([t('export.meta.limitation'), l])
  for (const g of m.dataGaps) out.push([t('export.meta.gap'), g])
  return out
}
