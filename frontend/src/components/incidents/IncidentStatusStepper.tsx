import { Check, Loader2 } from 'lucide-react'
import { useState } from 'react'
import { usePermissions } from '@/api/hooks/usePermissions'
import type { IncidentStatus, IncidentTransition } from '@/api/normalize'
import { Button } from '@/components/ui/button'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { t, type MessageKey } from '@/lib/i18n'
import { cn } from '@/lib/utils'
import { NEXT_STATUS, STEPS } from './incidentFlow'
import { ResolveConfirmDialog } from './ResolveConfirmDialog'

const ACTIONS: { to: IncidentTransition; perm: string; label: MessageKey; notYet: MessageKey; done: MessageKey }[] = [
  { to: 'acknowledged', perm: 'incidents.ack', label: 'incident.action.acknowledge', notYet: 'incident.action.alreadyAck', done: 'incident.action.alreadyAck' },
  { to: 'resolved', perm: 'incidents.resolve', label: 'incident.action.resolve', notYet: 'incident.action.needsAck', done: 'incident.action.final' },
]

/** Three steps (Open, Acknowledged, Resolved). Only the next valid action is enabled. Acknowledge is immediate; Resolve asks first. */
export function IncidentStatusStepper({ status, title, pending, pendingTo, forbidden, onChange, resolveBlocked }: {
  status: IncidentStatus
  title: string
  pending: boolean
  pendingTo?: IncidentTransition
  /** The backend answered 403 to a status change: all actions are disabled with an explanation. */
  forbidden: boolean
  onChange: (to: IncidentTransition, done: () => void, failed: () => void) => void
  /** Set = no direct resolve, because of the incident's ticket; the text says why. */
  resolveBlocked?: string
}) {
  const { can, denyReason } = usePermissions()
  const [confirming, setConfirming] = useState(false)
  const at = STEPS.indexOf(status)
  const next = NEXT_STATUS[status]

  return (
    <div className="space-y-3">
      <ol aria-label={t('incident.progress.label')} className="flex items-center gap-2 text-sm">
        {STEPS.map((s, i) => (
          <li
            key={s}
            aria-current={i === at ? 'step' : undefined}
            className={cn('flex items-center gap-2', i > at ? 'text-muted' : 'text-text', i === at && 'font-medium')}
          >
            {i > 0 && <span aria-hidden className={cn('h-px w-6 shrink-0', i <= at ? 'bg-primary' : 'bg-border')} />}
            <span
              aria-hidden
              className={cn(
                'grid size-5 place-items-center rounded-full border text-xs tabular-nums',
                i < at && 'border-primary bg-primary text-primary-fg',
                i === at && 'border-primary text-primary',
                i > at && 'border-border',
              )}
            >
              {i < at ? <Check className="size-3" /> : i + 1}
            </span>
            {t(`status.${s}`)}
          </li>
        ))}
      </ol>

      <div className="flex flex-wrap gap-2">
        {ACTIONS.map((a) => {
          // While a ticket is open the incident is resolved on the ticket, so this button gives way to the explanation.
          if (a.to === 'resolved' && resolveBlocked && status !== 'resolved') {
            return <p key={a.to} role="status" className="self-center text-sm text-muted">{resolveBlocked}</p>
          }
          // Missing permission disables the button BEFORE any request; a 403 from the server disables both afterwards.
          const missing = !can(a.perm)
          const enabled = next === a.to && !missing && !forbidden && !pending
          const busy = pending && pendingTo === a.to
          const reason = missing
            ? denyReason(a.perm)
            : forbidden
            ? t('incident.action.forbidden')
            : next === a.to
              ? undefined
              : STEPS.indexOf(a.to) <= at ? t(a.done) : t(a.notYet)
          const button = (
            <Button
              size="sm"
              variant={next === a.to ? 'default' : 'outline'}
              disabled={!enabled}
              aria-busy={busy || undefined}
              onClick={() => (a.to === 'resolved' ? setConfirming(true) : onChange(a.to, () => undefined, () => undefined))}
            >
              {busy && <Loader2 className="animate-spin motion-reduce:animate-none" aria-hidden />}
              {t(a.label)}
            </Button>
          )
          // A disabled button gets no pointer events, so the tooltip hangs on a focusable wrapper.
          return reason && !pending ? (
            <Tooltip key={a.to}>
              <TooltipTrigger asChild><span tabIndex={0} className="rounded-md focus-visible:outline-offset-2">{button}</span></TooltipTrigger>
              <TooltipContent>{reason}</TooltipContent>
            </Tooltip>
          ) : (
            <span key={a.to}>{button}</span>
          )
        })}
      </div>

      <ResolveConfirmDialog
        open={confirming && !resolveBlocked}
        pending={pending}
        title={title}
        onOpenChange={setConfirming}
        onConfirm={() => onChange('resolved', () => setConfirming(false), () => setConfirming(false))}
      />
    </div>
  )
}
