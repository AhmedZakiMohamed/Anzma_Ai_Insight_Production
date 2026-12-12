import type { Alert, IncidentDetail } from '@/api/normalize'
import { SeverityBadge } from '@/components/ui/SeverityBadge'
import { RelativeTime } from '@/components/ui/RelativeTime'
import { t } from '@/lib/i18n'

type Entry = { key: string; ts: string; rank: number; label: string; alert?: Alert }

/** First seen, each alert with details, last seen: all in time order (ties keep start first, end last). */
export function IncidentTimeline({ incident }: { incident: IncidentDetail }) {
  const entries: Entry[] = [
    { key: 'start', ts: incident.firstTs, rank: 0, label: t('incident.timeline.start') },
    ...incident.alerts.map((a) => ({ key: `a${a.id}`, ts: a.firstTs, rank: 1, label: a.title, alert: a })),
    { key: 'end', ts: incident.lastTs, rank: 2, label: t('incident.timeline.end') },
  ].sort((a, b) => Date.parse(a.ts) - Date.parse(b.ts) || a.rank - b.rank)

  return (
    <section className="space-y-2">
      <h3 className="text-sm font-semibold">{t('incident.timeline.title')}</h3>
      <ol className="space-y-2 border-s border-border ps-4 text-sm">
        {entries.map((e) => (
          <li key={e.key} className="relative">
            <span aria-hidden className="absolute -start-[1.3125rem] top-1.5 size-2 rounded-full bg-primary" />
            <div className="flex flex-wrap items-center gap-x-2">
              {e.alert && <SeverityBadge severity={e.alert.severity} />}
              <span className={e.alert ? undefined : 'text-muted'}>{e.label}</span>
            </div>
            <RelativeTime iso={e.ts} />
          </li>
        ))}
      </ol>
    </section>
  )
}
