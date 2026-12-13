import { t } from '@/lib/i18n'
import type { AnalyticsResult } from '@/api/normalize'

function safeJson(v: unknown): string {
  try {
    return JSON.stringify(v, null, 2) ?? String(v)
  } catch {
    return String(v)
  }
}

/** For support: identifiers and the untouched response, collapsed. */
export function TechnicalDetails({ result, raw }: { result: AnalyticsResult | null; raw: unknown }) {
  return (
    <details className="text-xs">
      <summary className="cursor-pointer text-muted">{t('analytics.tech.title')}</summary>
      <div className="mt-2 space-y-2">
        {result && (
          <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1">
            <dt className="text-muted">{t('analytics.tech.resultId')}</dt><dd dir="ltr" className="break-all">{result.resultId || '–'}</dd>
            <dt className="text-muted">{t('analytics.tech.traceId')}</dt><dd dir="ltr" className="break-all">{result.traceId || '–'}</dd>
            <dt className="text-muted">{t('analytics.tech.queryVersion')}</dt><dd dir="ltr" className="break-all">{result.queryVersion || '–'}</dd>
          </dl>
        )}
        <p className="text-muted">{t('analytics.tech.raw')}</p>
        <pre dir="ltr" className="max-h-96 max-w-full overflow-auto whitespace-pre-wrap break-words rounded-md border border-border bg-surface p-2">{safeJson(raw)}</pre>
      </div>
    </details>
  )
}
