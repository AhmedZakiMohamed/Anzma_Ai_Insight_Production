import { ChevronRight } from 'lucide-react'
import type { IncidentDetail } from '@/api/normalize'
import { ModuleLink } from '@/components/ui/ModuleLink'
import { SeverityBadge } from '@/components/ui/SeverityBadge'
import { StatusPill } from '@/components/ui/StatusPill'
import { t, tf } from '@/lib/i18n'

const PLAIN = 'flex items-center gap-2 px-2 py-2 text-sm'
const ROW = 'flex items-center gap-2 rounded-md px-2 py-2 text-sm hover:bg-surface-2 focus-visible:outline-offset-2'

/** Every alert id of the incident, in time order where times are known. Each row opens the alert at /alerts?alert=ID. */
export function IncidentAlertList({ incident }: { incident: IncidentDetail }) {
  const byId = new Map(incident.alerts.map((a) => [a.id, a]))
  const known = incident.alerts.slice().sort((a, b) => Date.parse(a.firstTs) - Date.parse(b.firstTs))
  const unknown = incident.alertIds.filter((id) => !byId.has(id))
  return (
    <section className="space-y-2">
      <h3 className="text-sm font-semibold">{t('incident.alerts.title')}</h3>
      {incident.alertIds.length === 0 && <p className="text-sm text-muted">{t('incident.alerts.empty')}</p>}
      <ul className="-mx-2 divide-y divide-border">
        {known.map((a) => (
          <li key={a.id}>
            <ModuleLink plainClassName={PLAIN} to={`/alerts?alert=${a.id}`} className={ROW}>
              <SeverityBadge severity={a.severity} />
              <span className="min-w-0 flex-1 truncate" title={a.title}>{a.title}</span>
              <StatusPill status={a.status} />
              <ChevronRight className="size-4 shrink-0 text-muted rtl:rotate-180" aria-hidden />
            </ModuleLink>
          </li>
        ))}
        {unknown.map((id) => (
          <li key={id}>
            <ModuleLink plainClassName={PLAIN} to={`/alerts?alert=${id}`} className={ROW} title={t('incident.alerts.noDetail.hint')}>
              <span dir="ltr" className="min-w-0 flex-1 truncate text-muted">{tf('incident.alerts.noDetail', { id })}</span>
              <ChevronRight className="size-4 shrink-0 text-muted rtl:rotate-180" aria-hidden />
            </ModuleLink>
          </li>
        ))}
      </ul>
    </section>
  )
}
