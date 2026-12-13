import type { IncidentDetail } from '@/api/normalize'
import { RelativeTime } from '@/components/ui/RelativeTime'
import { t } from '@/lib/i18n'

/** First seen and last seen. The server returns alerts only as ids, so there are no per-alert entries. */
export function IncidentTimeline({ incident }: { incident: IncidentDetail }) {
  const entries = [
    { key: 'start', ts: incident.firstTs, label: t('incident.timeline.start') },
    { key: 'end', ts: incident.lastTs, label: t('incident.timeline.end') },
  ]
  return (
    <section className="space-y-2">
      <h3 className="text-sm font-semibold">{t('incident.timeline.title')}</h3>
      <ol className="space-y-2 border-s border-border ps-4 text-sm">
        {entries.map((e) => (
          <li key={e.key} className="relative">
            <span aria-hidden className="absolute -start-[1.3125rem] top-1.5 size-2 rounded-full bg-primary" />
            <span className="text-muted">{e.label}</span>
            <div><RelativeTime iso={e.ts} /></div>
          </li>
        ))}
      </ol>
    </section>
  )
}
