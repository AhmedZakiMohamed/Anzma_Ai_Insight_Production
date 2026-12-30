import { Loader2 } from 'lucide-react'
import { useId, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { useCreateRequest, useTicketOptions } from '@/api/hooks/useTickets'
import { systemLabel } from '@/components/admin/scopeText'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Textarea } from '@/components/ui/textarea'
import { t, tf } from '@/lib/i18n'
import { personName } from '../teams/teamLogic'
import { emptyRequest, PRIORITIES, requestBody, requestErrors, type RequestDraft } from './ticketLogic'

const NONE = '__none__'

function Field({ id, label, error, children }: { id: string; label: string; error?: boolean; children: ReactNode }) {
  return (
    <div className="space-y-1.5">
      <Label htmlFor={id}>{label}</Label>
      {children}
      {error && <p id={`${id}-error`} className="text-xs text-critical">{t('ticket.request.required')}</p>}
    </div>
  )
}

function Choice({ id, value, onChange, placeholder, options, invalid }: {
  id: string
  value: string
  onChange: (v: string) => void
  placeholder?: string
  options: { value: string; label: string }[]
  invalid?: boolean
}) {
  return (
    <Select value={value} onValueChange={onChange}>
      <SelectTrigger id={id} className="w-full" aria-invalid={invalid} aria-describedby={invalid ? `${id}-error` : undefined}>
        <SelectValue placeholder={placeholder} />
      </SelectTrigger>
      <SelectContent>{options.map((o) => <SelectItem key={o.value} value={o.value}>{o.label}</SelectItem>)}</SelectContent>
    </Select>
  )
}

function Form({ draft: d, set, onCancel, onCreated }: {
  draft: RequestDraft
  set: (patch: Partial<RequestDraft>) => void
  onCancel: () => void
  onCreated: (id: number) => void
}) {
  const id = useId()
  const [touched, setTouched] = useState(false)
  const form = useRef<HTMLFormElement>(null)
  const options = useTicketOptions(true)
  const create = useCreateRequest()
  const errors = touched ? requestErrors(d) : {}
  const o = options.data
  // A system-limited user may not name "no system", so it is not offered and the first system stands in.
  const chosen = o?.buildings.filter((b) => !d.buildingId || String(b.building_id) === d.buildingId) ?? []
  const anySystem = chosen.every((b) => b.any_system)
  const system = d.system || (anySystem ? '' : o?.system_types[0]?.code ?? '')
  const team = o?.teams.find((x) => String(x.id) === d.teamId)
  const submit = (e: FormEvent) => {
    e.preventDefault()
    setTouched(true)
    if (Object.keys(requestErrors(d)).length > 0) {
      requestAnimationFrame(() => form.current?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus())
      return
    }
    create.mutate(requestBody(team?.can_direct ? { ...d, system } : { ...d, system, assignee: '', due: '' }), { onSuccess: (r) => onCreated(r.id) })
  }
  return (
    <form ref={form} onSubmit={submit} noValidate className="grid gap-4">
      {options.isError && <p role="alert" className="text-sm text-critical">{tf('ticket.request.options', { message: options.error.message })}</p>}
      {o && o.teams.length === 0 && <p role="status" className="text-sm text-muted">{t('ticket.request.noTeams')}</p>}
      <Field id={`${id}-title`} label={t('ticket.field.title')} error={errors.title}>
        <Input id={`${id}-title`} name="title" maxLength={200} autoComplete="off" value={d.title} onChange={(e) => set({ title: e.target.value })} aria-invalid={!!errors.title} aria-describedby={errors.title ? `${id}-title-error` : undefined} />
      </Field>
      <Field id={`${id}-building`} label={t('ticket.field.building')} error={errors.building}>
        <Choice
          id={`${id}-building`} value={d.buildingId} onChange={(v) => set({ buildingId: v })} placeholder={t('ticket.request.building')} invalid={!!errors.building}
          options={o?.buildings.map((b) => ({ value: String(b.building_id), label: b.name ?? b.building_code ?? String(b.building_id) })) ?? []}
        />
      </Field>
      <Field id={`${id}-team`} label={t('ticket.field.team')} error={errors.team}>
        <Choice
          id={`${id}-team`} value={d.teamId} onChange={(v) => set({ teamId: v, assignee: '' })} placeholder={t('ticket.request.team')} invalid={!!errors.team}
          options={o?.teams.map((x) => ({ value: String(x.id), label: x.name })) ?? []}
        />
      </Field>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field id={`${id}-system`} label={t('ticket.field.system')}>
          <Choice
            id={`${id}-system`} value={system || NONE} onChange={(v) => set({ system: v === NONE ? '' : v })}
            options={[...(anySystem ? [{ value: NONE, label: t('ticket.request.anySystem') }] : []), ...(o?.system_types.map((s) => ({ value: s.code, label: systemLabel(s.code) })) ?? [])]}
          />
        </Field>
        <Field id={`${id}-priority`} label={t('ticket.field.priority')}>
          <Choice
            id={`${id}-priority`} value={d.priority} onChange={(v) => set({ priority: v as RequestDraft['priority'] })}
            options={PRIORITIES.map((p) => ({ value: p, label: t(`ticket.priority.${p}`) }))}
          />
        </Field>
      </div>
      {team?.can_direct && (
        <div className="grid gap-4 sm:grid-cols-2">
          <Field id={`${id}-assignee`} label={t('ticket.request.assignee')}>
            <Choice
              id={`${id}-assignee`} value={d.assignee || NONE} onChange={(v) => set({ assignee: v === NONE ? '' : v })}
              options={[{ value: NONE, label: t('ticket.request.onDuty') }, ...team.members.map((p) => ({ value: String(p.user_id), label: `${personName(p)} · ${p.email}` }))]}
            />
          </Field>
          <Field id={`${id}-due`} label={t('ticket.request.due')}>
            <Input id={`${id}-due`} type="datetime-local" value={d.due ?? ''} onChange={(e) => set({ due: e.target.value })} />
          </Field>
        </div>
      )}
      <Field id={`${id}-equipment`} label={t('ticket.field.equipment')}>
        <Input id={`${id}-equipment`} name="equipment" maxLength={200} autoComplete="off" value={d.equipment} onChange={(e) => set({ equipment: e.target.value })} />
      </Field>
      <Field id={`${id}-notes`} label={t('ticket.field.notes')}>
        <Textarea id={`${id}-notes`} name="notes" maxLength={2000} value={d.notes} onChange={(e) => set({ notes: e.target.value })} />
      </Field>
      <DialogFooter>
        <Button type="button" variant="outline" disabled={create.isPending} onClick={onCancel}>{t('admin.confirm.cancel')}</Button>
        <Button type="submit" disabled={create.isPending || !o} aria-busy={create.isPending}>
          {create.isPending && <Loader2 className="animate-spin motion-reduce:animate-none" aria-hidden />}
          {t('ticket.request.submit')}
        </Button>
      </DialogFooter>
    </form>
  )
}

/** A tech request. The draft is kept here, so an accidental close does not lose it; Cancel goes back to `initial` (default: empty). */
export function RequestDialog({ open, initial, onClose, onCreated }: {
  open: boolean
  initial?: RequestDraft
  onClose: () => void
  onCreated: (id: number) => void
}) {
  const start = initial ?? emptyRequest()
  const [draft, setDraft] = useState(start)
  const set = (patch: Partial<RequestDraft>) => setDraft((prev) => ({ ...prev, ...patch }))
  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o) onClose() }}>
      <DialogContent className="max-h-[90vh] overflow-y-auto overscroll-contain">
        <DialogHeader>
          <DialogTitle>{t('ticket.request.title')}</DialogTitle>
          <DialogDescription>{t('ticket.request.description')}</DialogDescription>
        </DialogHeader>
        <Form
          draft={draft}
          set={set}
          onCancel={() => { setDraft(start); onClose() }}
          onCreated={(id) => { setDraft(start); onCreated(id) }}
        />
      </DialogContent>
    </Dialog>
  )
}
