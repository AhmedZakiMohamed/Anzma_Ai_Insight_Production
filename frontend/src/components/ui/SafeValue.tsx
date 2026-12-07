import { t } from '@/lib/i18n'

/** Renders any API value without ever passing an object/array as a React child. */
export function SafeValue({ value }: { value: unknown }) {
  if (value === null || value === undefined || value === '') return <>–</>
  if (typeof value === 'string' || typeof value === 'number') return <>{String(value)}</>
  if (typeof value === 'boolean') return <>{value ? t('common.yes') : t('common.no')}</>
  let json: string
  try {
    json = JSON.stringify(value, null, 2) ?? String(value)
  } catch {
    json = String(value)
  }
  return (
    <details className="text-xs">
      <summary className="cursor-pointer text-muted">{t('common.showJson')}</summary>
      <pre className="mt-1 max-w-full overflow-x-auto whitespace-pre-wrap break-words rounded-md border border-border bg-surface p-2">{json}</pre>
    </details>
  )
}
