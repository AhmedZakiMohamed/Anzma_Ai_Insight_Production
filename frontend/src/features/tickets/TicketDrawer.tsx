import type { ReactNode } from 'react'
import { isForbidden } from '@/api/errors'
import { useModules } from '@/api/hooks/useModules'
import { useTicket, useTicketAction } from '@/api/hooks/useTickets'
import type { TicketDetail } from '@/api/models/tickets'
import { systemLabel } from '@/components/admin/scopeText'
import { Evidence } from '@/components/incidents/IncidentDrawer'
import { ErrorState, ForbiddenState, LoadingSkeleton } from '@/components/states'
import { Button } from '@/components/ui/button'
import { ModuleLink } from '@/components/ui/ModuleLink'
import { RelativeTime } from '@/components/ui/RelativeTime'
import { SafeValue } from '@/components/ui/SafeValue'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { formatDateTime } from '@/lib/format'
import { t, tf } from '@/lib/i18n'
import { personName } from '../teams/teamLogic'
import { AssignForm } from './AssignForm'
import { DueForm, PickReason } from './HandOn'
import { TextAction } from './TextAction'
import { DueCountdown, EmailNotSent, Escalated, PriorityLabel, TicketStatusLabel } from './TicketBits'

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="contents">
      <dt className="text-muted">{label}</dt>
      <dd className="min-w-0 break-words">{children}</dd>
    </div>
  )
}

const Section = ({ children }: { children: ReactNode }) => <section className="space-y-3 border-t border-border pt-4">{children}</section>

const when = (iso: string) => <time dateTime={iso} dir="auto">{formatDateTime(iso)}</time>

/** Which actions exist is the server's decision (`ticket.actions`); nothing is derived from role or status here. */
function Body({ ticket }: { ticket: TicketDetail }) {
  const m = useTicketAction(ticket.id)
  const incidents = useModules().isModuleEnabled('incidents')
  const a = ticket.actions
  const busy = (action: string) => m.isPending && m.variables?.action === action
  return (
    <div className="space-y-4 px-4 pb-6">
      {a.can_start && <Button size="sm" disabled={m.isPending} onClick={() => m.mutate({ action: 'start' })}>{t('ticket.action.start')}</Button>}
      <dl className="grid grid-cols-[7rem_1fr] gap-x-4 gap-y-1.5 text-sm">
        <Field label={t('ticket.field.kind')}>{t(`ticket.kind.${ticket.kind}`)}</Field>
        <Field label={t('ticket.col.due')}><DueCountdown dueAt={ticket.due_at} resolvedAt={ticket.resolved_at} /></Field>
        <Field label={t('ticket.field.due')}>{when(ticket.due_at)}</Field>
        <Field label={t('ticket.field.created')}>{when(ticket.created_at)}</Field>
        <Field label={t('ticket.field.building')}>{ticket.building_code ?? t('common.na')}</Field>
        <Field label={t('ticket.field.system')}>{ticket.system_type_code ? systemLabel(ticket.system_type_code) : t('common.dash')}</Field>
        <Field label={t('ticket.field.equipment')}>{ticket.equipment || t('common.dash')}</Field>
        <Field label={t('ticket.field.team')}>{ticket.team_name}</Field>
        <Field label={t('ticket.field.owner')}>{ticket.owner ? personName(ticket.owner) : t('ticket.nobody')}</Field>
        <Field label={t('ticket.field.helpers')}>{ticket.helpers.length ? ticket.helpers.map(personName).join(', ') : t('ticket.nobody')}</Field>
        {ticket.notes && <Field label={t('ticket.field.notes')}>{ticket.notes}</Field>}
        {ticket.reason && <Field label={t('ticket.field.reason')}>{ticket.reason}</Field>}
        {ticket.resolved_by && <Field label={t('ticket.field.resolvedBy')}>{personName(ticket.resolved_by)}</Field>}
        {ticket.resolved_at && <Field label={t('ticket.field.resolvedAt')}>{when(ticket.resolved_at)}</Field>}
        {ticket.validation && <Field label={t('ticket.field.confirmedBy')}>{t(`ticket.validation.${ticket.validation}`)}</Field>}
      </dl>

      {(ticket.solution_approved || a.can_approve) && (
        <div className="flex flex-wrap items-center gap-3 text-sm">
          {ticket.solution_approved && <span className="font-medium">{t('ticket.solution.approved')}</span>}
          {a.can_approve && (
            <Button size="sm" variant="outline" disabled={m.isPending} aria-busy={busy('solution')}
              onClick={() => m.mutate({ action: 'solution', body: { approved: !ticket.solution_approved, reason: ticket.reason ?? '' } })}>
              {t(ticket.solution_approved ? 'ticket.solution.remove' : 'ticket.solution.approve')}
            </Button>
          )}
        </div>
      )}

      {ticket.past_solutions.length > 0 && (
        <Section>
          <h2 className="text-base font-semibold">{t('ticket.solutions.title')}</h2>
          <ul className="space-y-2 text-sm">
            {ticket.past_solutions.map((s) => (
              <li key={s.id} className="rounded-md border border-border p-2">
                <p className="text-xs text-muted" dir="ltr">{s.number}</p>
                <p className="whitespace-pre-wrap break-words">{s.reason}</p>
              </li>
            ))}
          </ul>
        </Section>
      )}

      {a.can_resolve && (
        <Section>
          <TextAction
            label={t('ticket.field.reason')}
            button={t('ticket.action.resolve')}
            hint={ticket.incident_id === null ? t('ticket.resolve.hint') : `${t('ticket.resolve.hint')} ${t('ticket.resolve.incident')}`}
            emptyReason={t('ticket.resolve.need')}
            pending={busy('resolve')}
            onSend={(reason) => m.mutate({ action: 'resolve', body: { reason } })}
          />
        </Section>
      )}
      {a.can_confirm && (
        <Section>
          <h2 className="text-base font-semibold">{t('ticket.confirm.title')}</h2>
          <Button size="sm" disabled={m.isPending} aria-busy={busy('confirm')} onClick={() => m.mutate({ action: 'confirm', body: { approved: true, note: '' } })}>
            {t('ticket.confirm.approve')}
          </Button>
          <TextAction
            label={t('ticket.confirm.returnLabel')} button={t('ticket.confirm.return')} emptyReason={t('ticket.text.need')} pending={busy('confirm')}
            onSend={(note) => m.mutate({ action: 'confirm', body: { approved: false, note } })}
          />
        </Section>
      )}
      {a.can_hand_over && ticket.hand_over_to.length > 0 && (
        <Section>
          <PickReason
            title={t('ticket.handOver.title')} pickLabel={t('ticket.handOver.to')} button={t('ticket.handOver.button')} pending={busy('hand-over')}
            options={ticket.hand_over_to.map((p) => ({ value: p.user_id, label: personName(p) }))}
            onSend={(owner_user_id, reason) => m.mutate({ action: 'hand-over', body: { owner_user_id, reason } })}
          />
        </Section>
      )}
      {a.can_send_back && (
        <Section>
          <TextAction
            label={t('ticket.sendBack.label')} button={t('ticket.sendBack.button')} emptyReason={t('ticket.text.need')} pending={busy('send-back')}
            onSend={(note) => m.mutate({ action: 'send-back', body: { note } })}
          />
        </Section>
      )}
      {a.can_reopen && (
        <Section>
          <TextAction
            label={t('ticket.reopen.label')} button={t('ticket.action.reopen')} emptyReason={t('ticket.text.need')} pending={busy('reopen')}
            onSend={(note) => m.mutate({ action: 'reopen', body: { note } })}
          />
        </Section>
      )}
      {a.can_assign && (
        <Section>
          <AssignForm
            // Starts again from the server's values after a save or someone else's change.
            key={[ticket.owner?.user_id, ...ticket.helpers.map((p) => p.user_id)].join()}
            ticket={ticket}
            pending={m.isPending}
            onSave={(owner_user_id, helper_user_ids) => m.mutate({ action: 'assign', body: { owner_user_id, helper_user_ids } })}
          />
        </Section>
      )}

      {a.can_change_due && (
        <Section>
          <DueForm pending={m.isPending} onSave={(due_at) => m.mutate({ action: 'due', body: { due_at } })} />
        </Section>
      )}
      {a.can_move && ticket.move_teams.length > 0 && (
        <Section>
          <PickReason
            title={t('ticket.move.title')} pickLabel={t('ticket.field.team')} button={t('ticket.move.button')} pending={busy('move')}
            options={ticket.move_teams.map((x) => ({ value: x.id, label: x.name }))}
            onSend={(team_id, reason) => m.mutate({ action: 'move', body: { team_id, reason } })}
          />
        </Section>
      )}

      <Section>
        <h2 className="text-base font-semibold">{t('ticket.messages.title')}</h2>
        {ticket.messages.length === 0 ? <p className="text-sm text-muted">{t('ticket.messages.none')}</p> : (
          <ul className="space-y-2 text-sm">
            {ticket.messages.map((msg) => (
              <li key={msg.id} className="rounded-md border border-border p-2">
                <p className="text-xs text-muted">{t(`ticket.message.${msg.kind}`)} · {msg.author ? personName(msg.author) : t('common.na')} · <RelativeTime iso={msg.created_at} /></p>
                <p className="whitespace-pre-wrap break-words">{msg.text}</p>
              </li>
            ))}
          </ul>
        )}
        {([['can_ask', 'question', 'ask'], ['can_answer', 'answer', 'answer']] as const).map(([flag, kind, name]) => a[flag] && (
          <TextAction
            key={kind} label={t(`ticket.${name}.label`)} button={t(`ticket.action.${name}`)} emptyReason={t('ticket.text.need')}
            pending={m.isPending && m.variables?.action === 'messages' && m.variables.body.kind === kind}
            onSend={(text, done) => m.mutate({ action: 'messages', body: { kind, text } }, { onSuccess: done })}
          />
        ))}
      </Section>

      {ticket.incident_id !== null && (
        <Section>
          <ModuleLink to={`/incidents?incident=${ticket.incident_id}`} className="text-sm text-primary underline">
            {tf('ticket.incident.link', { id: ticket.incident_id })}
          </ModuleLink>
          {incidents && <Evidence id={ticket.incident_id} />}
        </Section>
      )}

      {ticket.history.length > 0 && (
        <Section>
          <h2 className="text-base font-semibold">{t('ticket.history.title')}</h2>
          <ul className="space-y-1.5 text-sm">
            {ticket.history.map((h) => (
              <li key={h.id}>
                <span className="font-medium">{t(`ticket.history.${h.action}` as Parameters<typeof t>[0])}</span>
                <span className="text-muted"> · {h.actor ? personName(h.actor) : t('common.na')} · <RelativeTime iso={h.created_at} /></span>
                {h.detail !== null && h.detail !== '' && <div className="break-words"><SafeValue value={h.detail} /></div>}
              </li>
            ))}
          </ul>
        </Section>
      )}
    </div>
  )
}

/** Detail drawer. Open state is owned by the URL (?ticket=ID). */
export function TicketDrawer({ id, onClose, onCloseFocus }: {
  id: number | undefined
  onClose: () => void
  /** Returns true when it moved focus itself (back to the opening row). */
  onCloseFocus?: () => boolean
}) {
  const q = useTicket(id)
  const ticket = q.data
  return (
    <Sheet open={id !== undefined} onOpenChange={(o) => { if (!o) onClose() }}>
      <SheetContent className="w-full overflow-y-auto overscroll-contain sm:max-w-xl" onCloseAutoFocus={(e) => { if (onCloseFocus?.()) e.preventDefault() }}>
        <SheetHeader>
          <SheetTitle className="text-xl">{ticket ? `${ticket.number} · ${ticket.title}` : t('ticket.detail.title')}</SheetTitle>
          <SheetDescription asChild>
            <div className="flex flex-wrap items-center gap-3">
              {ticket ? (
                <>
                  <TicketStatusLabel status={ticket.status} />
                  <PriorityLabel priority={ticket.priority} />
                  {ticket.escalated && <Escalated />}
                  {ticket.email_not_sent && <EmailNotSent />}
                </>
              ) : t('ticket.detail.description')}
            </div>
          </SheetDescription>
        </SheetHeader>
        {q.isPending && id !== undefined && <div className="px-4"><LoadingSkeleton rows={6} /></div>}
        {q.isError && (
          <div className="px-4">
            {isForbidden(q.error) ? <ForbiddenState message={q.error.message} /> : <ErrorState error={q.error} onRetry={() => void q.refetch()} />}
          </div>
        )}
        {ticket && <Body key={ticket.id} ticket={ticket} />}
      </SheetContent>
    </Sheet>
  )
}
