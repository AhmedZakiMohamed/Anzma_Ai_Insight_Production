import type { ChatSource } from '@/api/normalize'
import { t, tf } from '@/lib/i18n'

/** One readable line for a source: the part after "result=" (the service's own summary) or the first line, shortened. */
function summary(text: string): string {
  const m = /result=([^\n]+)$/.exec(text)
  const line = (m ? m[1] : text.trim().split('\n')[0]) ?? ''
  return line.length > 140 ? `${line.slice(0, 140)}…` : line
}

/** Evidence behind an answer. Text only (never HTML). The full source text can be a long query, so it stays collapsed. */
export function SourceList({ sources }: { sources: ChatSource[] }) {
  if (sources.length === 0) return <p className="text-sm text-muted">{t('chat.sources.none')}</p>
  return (
    <section aria-label={tf('chat.sources.title', { n: sources.length })} className="space-y-1.5">
      <h3 className="text-xs font-medium text-muted">{tf('chat.sources.title', { n: sources.length })}</h3>
      <ul className="space-y-1.5">
        {sources.map((s, i) => (
          <li key={`${s.ref}-${i}`} className="rounded-md border border-border bg-surface">
            <div className="flex items-start gap-2 px-2.5 py-1.5 text-sm">
              <span className="shrink-0 rounded-sm border border-border-strong px-1.5 text-xs font-medium tabular-nums" dir="ltr">{s.ref || t('chat.sources.noRef')}</span>
              <span className="min-w-0 break-words" dir="auto">{summary(s.text) || t('chat.meta.unknown')}</span>
            </div>
            {s.text.trim() !== '' && (
              <details>
                <summary className="cursor-pointer border-t border-border px-2.5 py-1 text-xs text-muted focus-visible:outline-offset-2">{t('chat.sources.show')}</summary>
                <pre dir="auto" className="max-h-64 overflow-auto whitespace-pre-wrap break-words border-t border-border px-2.5 py-2 text-xs text-start">{s.text}</pre>
              </details>
            )}
          </li>
        ))}
      </ul>
    </section>
  )
}
