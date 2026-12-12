/** Neutral export structure: built once from the displayed result, consumed by every writer. */
export const MAX_EXPORT_ROWS = 10_000

export type ExportColumnType = 'string' | 'number' | 'datetime'
export type ExportCell = string | number | null

export interface ExportColumn { key: string; header: string; type: ExportColumnType }

export interface ExportMeta {
  reportName: string
  /** Analysis code, used for the file name. */
  analysis: string
  /** Filters exactly as applied (already localized labels and values). */
  filters: { label: string; value: string }[]
  /** Building code for the file name; undefined means all buildings. */
  buildingCode?: string
  windowStart: string
  windowEnd: string
  /** ISO 8601 UTC */
  asOf: string
  /** ISO 8601 UTC */
  generatedAt: string
  calculationVersion?: string
  resultId?: string
  limitations: string[]
  dataGaps: string[]
  totalRows: number
  includedRows: number
}

export interface ExportDocument {
  title: string
  meta: ExportMeta
  columns: ExportColumn[]
  rows: Record<string, ExportCell>[]
}

export type ExportFormat = 'xlsx' | 'json' | 'pdf'
