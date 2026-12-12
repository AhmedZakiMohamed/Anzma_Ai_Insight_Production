import type { ChatSource } from '@/api/normalize'
import { t, tf } from '@/lib/i18n'

/** Evidence behind an answer: each source's ref and text as supplied. The text can be long (e.g. a query), so it is collapsed. */
export function SourceList({ sources }: { sources: ChatSource[] }) {
  if (sources.length === 0) return <p className="text-sm text-muted">{t('chat.sources.none')}</p>
  return (
    <section aria-label={tf('chat.sources.title', { n: sources.length })} className="space-y-1.5">
      <h3 className="text-xs font-medium text-muted">{tf('chat.sources.title', { n: sources.length })}</h3>
      <ul className="space-y-1.5">
        {sources.map((s, i) => (
          <li key={`${s.ref}-${i}`} className="rounded-md border border-border bg-surface">
            <details className="group">
              <summary className="flex cursor-pointer items-center gap-2 px-2.5 py-1.5 text-sm focus-visible:outline-offset-2">
                <span className="rounded-sm border border-border-strong px-1.5 text-xs font-medium tabular-nums" dir="ltr">{s.ref}</span>
                <span className="text-muted">{t('chat.sources.show')}</span>
              </summary>
              <pre dir="ltr" className="max-h-64 overflow-auto whitespace-pre-wrap break-words border-t border-border px-2.5 py-2 text-xs text-start">{s.text}</pre>
            </details>
          </li>
        ))}
      </ul>
    </section>
  )
}
