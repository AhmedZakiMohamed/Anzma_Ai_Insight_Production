import { CircleCheck, CircleHelp, TriangleAlert } from 'lucide-react'
import type { AnalyticsResult } from '@/api/normalize'
import { systemDbLabel } from '@/api/normalize'
import { formatDateTime, formatNumber } from '@/lib/format'
import { t, tDynamic, tf, type MessageKey } from '@/lib/i18n'

function when(iso: string): string {
  try {
    return iso ? formatDateTime(iso) : '–'
  } catch {
    return iso || '–'
  }
}

/** Translated label for a known code; unknown codes are shown as `fallback` with the raw value. */
function known(key: string, fallback: MessageKey, value: string): string {
  const label = tDynamic(key, fallback)
  return label === t(fallback) ? tf(fallback, { value }) : label
}

function Item({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-xs text-muted">{label}</dt>
      <dd className="text-sm font-medium">{children}</dd>
    </div>
  )
}

/** Summary strip: analysis, period, scope, generation time, row count. */
export function ResultSummary({ result, buildingName }: { result: AnalyticsResult; buildingName?: string }) {
  const analysis = result.analysis ? t(`analytics.analysis.${result.analysis}` as MessageKey) : result.tool
  const building = result.building ? (buildingName ?? result.building) : t('analytics.form.building.all')
  return (
    <dl className="grid grid-cols-2 gap-x-4 gap-y-2 sm:grid-cols-3 xl:grid-cols-5">
      <Item label={t('analytics.summary.analysis')}>{analysis}</Item>
      <Item label={t('analytics.summary.period')}><span dir="ltr">{tf('export.window', { start: result.start, end: result.end })}</span></Item>
      <Item label={t('analytics.summary.scope')}>
        {building}
        {result.systems.length > 0 && <span className="block text-xs font-normal text-muted">{tf('analytics.summary.systems', { systems: result.systems.map(systemDbLabel).join(', ') })}</span>}
      </Item>
      <Item label={t('analytics.summary.generated')}>{when(result.generatedAt)}</Item>
      <Item label={t('analytics.summary.rows')}>
        {result.rows.length === result.totalRows ? formatNumber(result.totalRows) : tf('analytics.summary.rowsOfTotal', { shown: formatNumber(result.rows.length), total: formatNumber(result.totalRows) })}
      </Item>
    </dl>
  )
}

/** Icon AND text. Completeness is "not confirmed" unless the service explicitly said complete; it never implies everything was checked. */
export function QualityIndicator({ result }: { result: AnalyticsResult }) {
  const ok = result.completeConfirmed
  const Icon = ok ? CircleCheck : CircleHelp
  const extra = [
    result.status && known(`analytics.status.${result.status}`, 'analytics.quality.status', result.status),
    result.quality && known(`analytics.quality.${result.quality}`, 'analytics.quality.source', result.quality),
  ].filter(Boolean)
  return (
    <div className={`flex items-start gap-2 rounded-md border p-3 text-sm ${ok ? 'border-ok bg-ok-bg text-ok' : 'border-warning bg-warning-bg text-warning'}`}>
      <Icon className="mt-0.5 size-4 shrink-0" aria-hidden />
      <div>
        <p className="font-medium">{t(ok ? 'analytics.quality.confirmed' : 'analytics.quality.unconfirmed')}</p>
        {!ok && <p>{t('analytics.quality.unconfirmed.hint')}</p>}
        {extra.length > 0 && <p className="text-xs">{extra.join(' · ')}</p>}
      </div>
    </div>
  )
}

export function TruncatedNotice({ result }: { result: AnalyticsResult }) {
  return (
    <div role="status" className="flex items-start gap-2 rounded-md border border-warning bg-warning-bg p-3 text-sm text-warning">
      <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden />
      <div>
        <p className="font-medium">{t('analytics.truncated.title')}</p>
        <p>{tf('analytics.truncated.body', { shown: formatNumber(result.rows.length), total: formatNumber(result.totalRows) })}</p>
      </div>
    </div>
  )
}

export function LimitationNotes({ items }: { items: string[] }) {
  if (items.length === 0) return null
  return (
    <section aria-labelledby="analytics-notes">
      <h3 id="analytics-notes" className="text-sm font-semibold">{t('analytics.notes.title')}</h3>
      <ul className="ms-4 list-disc text-sm">{items.map((x, i) => <li key={i}>{x}</li>)}</ul>
    </section>
  )
}
