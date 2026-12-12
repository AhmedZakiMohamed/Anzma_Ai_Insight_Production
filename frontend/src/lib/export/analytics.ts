import type { AnalyticsResult, AnalyticsRun } from '@/api/normalize'
import { t, type MessageKey } from '@/lib/i18n'
import { MAX_EXPORT_ROWS, type ExportDocument } from './types'

/** Builds the neutral export from the result exactly as displayed (same run, same building filter and window). Rows beyond MAX_EXPORT_ROWS are left out and counted in meta. */
export function buildAnalyticsExport(result: AnalyticsResult, run: AnalyticsRun, buildingLabel: string, now = new Date()): ExportDocument {
  const name = t(`analytics.analysis.${run.analysis}` as MessageKey)
  const rows = result.rows.length > MAX_EXPORT_ROWS ? result.rows.slice(0, MAX_EXPORT_ROWS) : result.rows
  return {
    title: name,
    meta: {
      reportName: name,
      analysis: run.analysis,
      filters: [{ label: t('analytics.form.building'), value: buildingLabel }],
      buildingCode: run.building,
      windowStart: run.startDate,
      windowEnd: run.endDate,
      asOf: result.asOf,
      generatedAt: now.toISOString(),
      calculationVersion: result.calculationVersion,
      resultId: result.resultId,
      limitations: result.limitations,
      dataGaps: result.dataGaps,
      totalRows: result.rows.length,
      includedRows: rows.length,
    },
    columns: result.columns,
    rows,
  }
}
