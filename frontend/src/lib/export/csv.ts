import { evidenceRefs, type AnalyticsResult } from '@/api/normalize'
import { tDynamic, t } from '@/lib/i18n'

/** Cells starting with one of these are read as formulas by spreadsheets. */
const FORMULA_START = /^[=+\-@\t\r]/

function cell(value: unknown, type: string): string {
  if (value === null || value === undefined) return ''
  if (type === 'integer' && typeof value === 'number') return String(value)
  let text: string
  if (Array.isArray(value)) {
    const refs = evidenceRefs(value)
    text = refs.length === value.length && refs.every((r) => r.sourceCode || r.sourceEventId)
      ? refs.map((r) => `${r.sourceCode}:${r.sourceEventId}`).join(';')
      : value.map((v) => (typeof v === 'object' ? '' : String(v))).filter(Boolean).join(';')
  } else if (typeof value === 'object') text = ''
  else text = String(value)
  return FORMULA_START.test(text) ? `'${text}` : text
}

const quote = (s: string) => (/[",\r\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s)

/** Header label: translated when the column is known, else the key. */
export function columnLabel(key: string): string {
  const label = tDynamic(`analytics.col.${key}`, 'analytics.col.unknown')
  return label === t('analytics.col.unknown') ? key : label
}

/** UTF-8 with BOM (so Excel reads it as UTF-8), CRLF rows, every row of the result as received. */
export function analyticsCsv(result: AnalyticsResult): Blob {
  const head = result.columns.map((c) => quote(cell(columnLabel(c.key), 'string'))).join(',')
  const lines = result.rows.map((r) => result.columns.map((c) => quote(cell(r[c.key], c.type))).join(','))
  return new Blob(['﻿' + [head, ...lines].join('\r\n') + '\r\n'], { type: 'text/csv;charset=utf-8' })
}

/** <tool>_<start>_<end>.csv, limited to safe characters. */
export function analyticsCsvName(result: AnalyticsResult): string {
  const part = (s: string) => s.replace(/[^A-Za-z0-9_.-]+/g, '-') || 'x'
  return `${part(result.tool)}_${part(result.start)}_${part(result.end)}.csv`
}
