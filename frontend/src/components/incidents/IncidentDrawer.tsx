import type { ReactNode } from 'react'
import { useState } from 'react'
import { Link } from 'react-router'
import { usePermissions } from '@/api/hooks/usePermissions'
import { useTickets } from '@/api/hooks/useTickets'
import { openTicket, resolveBlocked } from '@/features/tickets/ticketLogic'
import { useIncident, useIncidentEvidence, useIncidentStatus } from '@/api/hooks/useIncidents'
import { isForbidden } from '@/api/errors'
import type { Incident, IncidentDetail, IncidentTransition } from '@/api/normalize'
import { EvidencePanel } from '@/components/alerts/EvidencePanel'
import { ErrorState, ForbiddenState, LoadingSkeleton } from '@/components/states'
import { RelativeTime } from '@/components/ui/RelativeTime'
import { SeverityBadge } from '@/components/ui/SeverityBadge'
import { Skeleton } from '@/components/ui/skeleton'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { StatusPill } from '@/components/ui/StatusPill'
import { formatNumber } from '@/lib/format'
import { t, tf } from '@/lib/i18n'
import { ruleLabel } from './incidentColumns'
import { IncidentAlertList } from './IncidentAlertList'
import { IncidentStatusStepper } from './IncidentStatusStepper'
import { IncidentTimeline } from './IncidentTimeline'

const FIELDS = 'grid grid-cols-[7rem_1fr] gap-x-4 gap-y-1.5 text-sm'

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="contents">
      <dt className="text-muted">{label}</dt>
      <dd>{children}</dd>
    </div>
  )
}

export function Evidence({ id }: { id: number }) {
  const q = useIncidentEvidence(id)
  if (q.isPending) return <LoadingSkeleton rows={3} />
  if (q.isError)
    return isForbidden(q.error)
      ? <ForbiddenState message={q.error.message} />
      : <ErrorState error={q.error} onRetry={() => void q.refetch()} />
  const ev = q.data
  const withRows = ev.alerts.filter((a) => a.evidence.events.length > 0 || Object.keys(a.evidence.facts).length > 0)
  return (
    <div className="space-y-5">
      <h2 className="text-base font-semibold">{t('evidence.title')}</h2>
      {withRows.length === 0 && <p className="text-sm text-muted">{t('incident.evidence.none')}</p>}
      {withRows.length > 0 && <p className="text-sm text-muted">{tf('incident.evidence.summary', { verified: formatNumber(ev.verified), total: formatNumber(ev.total) })}</p>}
      {ev.unverified.length > 0 && (
        <ul className="space-y-1 text-sm text-critical">
          {ev.unverified.map((u, i) => <li key={`${u.alertId}-${u.ref}-${i}`}>{t('incident.evidence.unverified')}: {u.alertId === null ? t('common.na') : tf('incident.alerts.noDetail', { id: u.alertId })} · {u.ref || t('common.na')} · {u.problem || t('common.na')}</li>)}
        </ul>
      )}
      {withRows.map((a, i) => (
        <EvidencePanel
          key={`${a.alertId}-${i}`}
          heading={tf('incident.evidence.alert', { id: a.alertId, rule: a.ruleId || t('common.na') })}
          showThresholds={false}
          showExplanation={false}
          evidence={a.evidence}
          explanation={null}
          explanationSource={null}
        />
      ))}
    </div>
  )
}

function Body({ incident, onAnnounce }: { incident: IncidentDetail; onAnnounce: (text: string) => void }) {
  const m = useIncidentStatus()
  const { can } = usePermissions()
  // Without tickets.view the lookup is skipped; the server still refuses to resolve while a ticket is open (409).
  const tickets = useTickets({ incident_id: incident.id, limit: 50 }, can('tickets.view'))
  const ticket = openTicket(tickets.data?.items)
  const linked = ticket ?? tickets.data?.items[0]
  const change = (to: IncidentTransition, done: () => void, failed: () => void) =>
    m.mutate(
      { id: incident.id, status: to, title: incident.title },
      {
        onSuccess: () => { done(); onAnnounce(tf('incident.result', { title: incident.title, done: t(`incident.done.${to}`) })) },
        onError: () => { failed(); onAnnounce(t('incident.error.announce')) },
      },
    )
  return (
    <div className="space-y-5 px-4 pb-6">
      <IncidentStatusStepper
        status={incident.status}
        title={incident.title}
        pending={m.isPending}
        pendingTo={m.variables?.status}
        forbidden={isForbidden(m.error)}
        onChange={change}
        resolveBlocked={
          !resolveBlocked({ pending: tickets.isLoading, items: tickets.data?.items }) ? undefined
            : ticket ? tf('incident.ticket.open', { number: ticket.number }) : t('incident.ticket.pending')
        }
      />
      {linked && (
        <Link to={`/tickets?ticket=${linked.id}`} className="block text-sm text-primary underline">
          {tf('incident.ticket.link', { number: linked.number })}
        </Link>
      )}
      <hr className="border-border" />
      <dl className={FIELDS}>
        <Field label={t('incident.field.location')}>{incident.building} · {incident.zone}</Field>
        <Field label={t('incident.field.rule')}>{ruleLabel(incident.groupingRule)}</Field>
        <Field label={t('incident.field.firstSeen')}><RelativeTime iso={incident.firstTs} /></Field>
        <Field label={t('incident.field.lastSeen')}><RelativeTime iso={incident.lastTs} /></Field>
        <Field label={t('incident.field.alerts')}>{formatNumber(incident.alertIds.length)}</Field>
      </dl>
      <hr className="border-border" />
      <IncidentTimeline incident={incident} />
      <hr className="border-border" />
      <IncidentAlertList incident={incident} />
      <hr className="border-border" />
      <Evidence id={incident.id} />
    </div>
  )
}

/** Detail drawer. Open state is owned by the URL (?incident=ID). `preview` is the list row, shown while the detail loads. */
export function IncidentDrawer({ id, preview, onClose, onCloseFocus }: {
  id: number | undefined
  preview: Incident | undefined
  onClose: () => void
  /** Returns true when it moved focus itself (back to the opening row). */
  onCloseFocus?: () => boolean
}) {
  const q = useIncident(id)
  const [announcement, setAnnouncement] = useState('')
  const head = q.data ?? preview
  return (
    <Sheet open={id !== undefined} onOpenChange={(o) => { if (!o) { setAnnouncement(''); onClose() } }}>
      <SheetContent
        className="w-full overflow-y-auto sm:max-w-xl"
        onCloseAutoFocus={(e) => { if (onCloseFocus?.()) e.preventDefault() }}
      >
        <SheetHeader>
          <SheetTitle className="text-xl">{head ? head.title : t('incident.detail.title')}</SheetTitle>
          <SheetDescription asChild>
            <div className="flex flex-wrap items-center gap-2">
              {head ? (
                <>
                  <SeverityBadge severity={head.severity} />
                  <StatusPill status={head.status} />
                </>
              ) : (
                <Skeleton className="h-5 w-40" aria-hidden />
              )}
            </div>
          </SheetDescription>
        </SheetHeader>
        <p className="sr-only" role="status" aria-live="polite">{announcement}</p>
        {q.isPending && q.fetchStatus !== 'idle' && <div className="px-4"><LoadingSkeleton rows={6} /></div>}
        {q.isError && (
          <div className="px-4">
            {isForbidden(q.error) ? (
              <ForbiddenState message={q.error.message} />
            ) : (
              <ErrorState error={q.error} onRetry={() => void q.refetch()} />
            )}
          </div>
        )}
        {q.data && <Body incident={q.data} onAnnounce={setAnnouncement} />}
      </SheetContent>
    </Sheet>
  )
}
