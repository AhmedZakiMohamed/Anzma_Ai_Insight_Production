import type { ReactNode } from 'react'
import { useState } from 'react'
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

function Evidence({ id }: { id: number }) {
  const q = useIncidentEvidence(id)
  if (q.isPending) return <LoadingSkeleton rows={3} />
  if (q.isError)
    return isForbidden(q.error)
      ? <ForbiddenState message={q.error.message} />
      : <ErrorState error={q.error} onRetry={() => void q.refetch()} />
  return <EvidencePanel evidence={q.data} explanation={null} explanationSource={null} showExplanation={false} noneText={t('incident.evidence.none')} />
}

function Body({ incident, onAnnounce }: { incident: IncidentDetail; onAnnounce: (text: string) => void }) {
  const m = useIncidentStatus()
  const change = (to: IncidentTransition, done: () => void) =>
    m.mutate(
      { id: incident.id, status: to, title: incident.title },
      { onSuccess: () => { done(); onAnnounce(tf('incident.result', { title: incident.title, done: t(`incident.done.${to}`) })) } },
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
      />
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
