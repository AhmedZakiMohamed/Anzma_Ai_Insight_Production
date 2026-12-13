import { evidenceRefs } from '@/api/normalize'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { formatNumber } from '@/lib/format'
import { t, tf } from '@/lib/i18n'

/** evidence_refs as a count; opens a small list of source_code / source_event_id. Never raw JSON. */
export function EvidenceCell({ value }: { value: unknown }) {
  const refs = evidenceRefs(value)
  if (refs.length === 0) return <span className="text-muted">–</span>
  const label = refs.length === 1 ? t('analytics.evidence.count.one') : tf('analytics.evidence.count', { count: formatNumber(refs.length) })
  return (
    <Popover>
      <PopoverTrigger asChild>
        <button type="button" aria-label={label} className="rounded-sm px-1 text-primary underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-offset-2">
          <span dir="ltr" className="tabular-nums">{formatNumber(refs.length)}</span>
        </button>
      </PopoverTrigger>
      <PopoverContent className="max-h-64 w-72 overflow-auto p-3 text-sm">
        <p className="mb-2 font-medium">{t('analytics.evidence.title')}</p>
        <ul className="space-y-1">
          {refs.map((r, i) => (
            <li key={i} dir="ltr" className="break-all text-start">{tf('analytics.evidence.item', { code: r.sourceCode || '–', id: r.sourceEventId || '–' })}</li>
          ))}
        </ul>
      </PopoverContent>
    </Popover>
  )
}
