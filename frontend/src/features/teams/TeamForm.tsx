import { Loader2, Plus, Trash2, TriangleAlert } from 'lucide-react'
import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { usePermissions } from '@/api/hooks/usePermissions'
import { useCreateTeam, useDeleteTeam, useTeamOptions, useTeamRoles, useUpdateTeam } from '@/api/hooks/useTeams'
import type { Team, TeamRule } from '@/api/models/teams'
import { DisabledReason } from '@/components/admin/DisabledReason'
import { buildingLabel, systemLabel } from '@/components/admin/scopeText'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Textarea } from '@/components/ui/textarea'
import { t, tf } from '@/lib/i18n'
import { PeopleField } from './PeopleField'
import { RoleQuestionDialog } from './RoleQuestionDialog'
import { createBody, draftOf, dropFromSchedule, emptyDraft, LIMITS, losingRole, patchBody, personName, setSlot, validateDraft, WEEKDAYS, type Draft, type DraftError } from './teamLogic'

const ALL = '__all__'
const NOBODY = '__none__'
const SEVERITIES = ['info', 'warning', 'critical'] as const
const WHEN = ['always', 'working', 'outside'] as const
const SLOTS = [['working_user_id', 'working'], ['outside_user_id', 'outside']] as const

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <fieldset className="space-y-3 border-t border-border pt-4">
      <legend className="pe-2 text-sm font-medium">{title}</legend>
      {children}
    </fieldset>
  )
}

/** `aria` goes on the control; `note` under it shows the hint, or the error once there is one. */
function fieldAria(id: string, error: string | undefined, hint?: string) {
  return {
    aria: { id, 'aria-invalid': !!error, 'aria-describedby': error || hint ? `${id}-note` : undefined },
    note: (error || hint) && <p id={`${id}-note`} className={error ? 'text-xs text-critical' : 'text-xs text-muted'}>{error ?? hint}</p>,
  }
}

export function TeamWarnings({ team }: { team: Team }) {
  if (team.warnings.length === 0) return null
  return (
    <div role="status" className="flex items-start gap-2 rounded-md border border-warning bg-warning-bg p-3 text-sm text-warning">
      <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden />
      <ul>{team.warnings.map((w) => <li key={w.code}>{w.message}</li>)}</ul>
    </div>
  )
}

/** One form, one Save. `team` undefined = a new team. */
export function TeamForm({ team, onDirty, onCreated, onDeleted, onCancel }: {
  team: Team | undefined
  onDirty: (dirty: boolean) => void
  onCreated: (team: Team) => void
  onDeleted: () => void
  onCancel: () => void
}) {
  const id = useId()
  // The team the draft was taken from. Comparing with the live `team` would turn another admin's changes (after a refetch)
  // into edits of this user, and Save would revert them.
  const [base, setBase] = useState(team)
  const [d, setDraft] = useState<Draft>(() => (team ? draftOf(team) : emptyDraft()))
  const set = (patch: Partial<Draft>) => setDraft((prev) => ({ ...prev, ...patch }))
  const [touched, setTouched] = useState(false)
  const [asking, setAsking] = useState<'save' | 'delete'>()
  const form = useRef<HTMLFormElement>(null)

  const roles = useTeamRoles()
  const options = useTeamOptions()
  const create = useCreateTeam()
  const update = useUpdateTeam()
  const del = useDeleteTeam()
  const { denyReason } = usePermissions()
  // The server asks for users.manage whenever this change gives or removes a role.
  const noUsers = denyReason('users.manage') ? t('teams.needsUsersManage') : undefined

  const patch = base ? patchBody(d, base) : undefined
  const dirty = patch ? Object.keys(patch).length > 0 : JSON.stringify(d) !== JSON.stringify(emptyDraft())
  useEffect(() => onDirty(dirty), [dirty, onDirty])
  const pending = create.isPending || update.isPending

  const errors = validateDraft(d)
  const message = (e: DraftError | undefined, max?: number) =>
    !touched || !e ? undefined
      : e === 'tooLong' ? tf('roles.field.tooLong', { max: max! })
      : e === 'hours' ? tf('teams.error.hours', { max: LIMITS.hours })
      : e === 'duplicate' ? t('teams.error.duplicateRule')
      : t('teams.error.required')

  const roleChoices = roles.data?.items ?? (base ? [{ role_id: base.role_id, name: base.role_name }] : [])
  const buildingNames = new Map(options.data?.buildings.map((b) => [b.code, b.name]))
  const buildings = [...new Set([...buildingNames.keys(), ...d.rules.flatMap((r) => r.building_code ?? [])])]
  const systems = [...new Set([...(options.data?.systemCodes ?? []), ...d.rules.flatMap((r) => r.system_type_code ?? [])])]
  const setRule = (i: number, p: Partial<TeamRule>) => set({ rules: d.rules.map((r, k) => (k === i ? { ...r, ...p } : r)) })

  const save = (removeRole: boolean) => {
    if (!team) return create.mutate(createBody(d), { onSuccess: onCreated })
    update.mutate({ id: team.team_id, patch: removeRole ? { ...patch, remove_role: true } : patch! }, {
      // Start again from what the server saved.
      onSuccess: (saved) => { setBase(saved); setDraft(draftOf(saved)); setTouched(false) },
      onSettled: () => setAsking(undefined),
    })
  }
  const submit = (e: FormEvent) => {
    e.preventDefault()
    setTouched(true)
    if (Object.keys(errors).length > 0) {
      requestAnimationFrame(() => form.current?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus())
      return
    }
    if (base && losingRole(d, base).length > 0) setAsking('save')
    else save(false)
  }

  const name = fieldAria(`${id}-name`, message(errors.name, LIMITS.name))
  const helps = fieldAria(`${id}-helps`, message(errors.helpsWith, LIMITS.helpsWith), t('teams.field.helpsWith.hint'))
  const role = fieldAria(`${id}-role`, message(errors.role), noUsers ?? t('teams.field.role.hint'))
  const notes = fieldAria(`${id}-notes`, message(errors.notes, LIMITS.notes))
  const escalate = fieldAria(
    `${id}-escalate`,
    touched && errors.escalate ? tf('teams.error.delay', { max: LIMITS.hours }) : undefined,
    t('teams.field.escalate.hint'),
  )
  const losing = base ? losingRole(d, base) : []

  return (
    <>
      <form ref={form} onSubmit={submit} noValidate className="space-y-4 px-4 pb-4">
        {team && <TeamWarnings team={team} />}
        <div className="space-y-1.5">
          <Label htmlFor={`${id}-name`}>{t('teams.field.name')}</Label>
          <Input {...name.aria} name="team-name" autoComplete="off" value={d.name} onChange={(e) => set({ name: e.target.value })} />
          {name.note}
        </div>
        <div className="space-y-1.5">
          <Label htmlFor={`${id}-helps`}>{t('teams.field.helpsWith')}</Label>
          <Textarea {...helps.aria} name="helps-with" value={d.helpsWith} onChange={(e) => set({ helpsWith: e.target.value })} />
          {helps.note}
        </div>
        <div className="space-y-1.5">
          <Label htmlFor={`${id}-role`}>{t('teams.field.role')}</Label>
          <Select
            value={d.roleId === null ? '' : String(d.roleId)} onValueChange={(v) => set({ roleId: Number(v) })}
            disabled={!!noUsers}
          >
            <SelectTrigger {...role.aria} className="w-full"><SelectValue placeholder={t('teams.field.role.placeholder')} /></SelectTrigger>
            <SelectContent>{roleChoices.map((r) => <SelectItem key={r.role_id} value={String(r.role_id)}>{r.name}</SelectItem>)}</SelectContent>
          </Select>
          {role.note}
          {roles.isError && <p role="alert" className="text-xs text-critical">{tf('teams.roles.unavailable', { message: roles.error.message })}</p>}
        </div>

        <Section title={t('teams.section.people')}>
          <PeopleField
            label={t('teams.field.members')} chosen={d.members} disabledReason={noUsers ?? (d.members.length >= LIMITS.members ? tf('teams.members.max', { max: LIMITS.members }) : undefined)}
            onPick={(p) => set({ members: [...d.members, p] })}
            onRemove={(p) => set({ members: d.members.filter((m) => m.user_id !== p.user_id), onDutyId: d.onDutyId === p.user_id ? null : d.onDutyId, schedule: dropFromSchedule(d.schedule, p.user_id) })}
          />
          <div className="space-y-1.5">
            <Label htmlFor={`${id}-duty`}>{t('teams.field.onDuty')}</Label>
            <Select value={d.onDutyId === null ? NOBODY : String(d.onDutyId)} onValueChange={(v) => set({ onDutyId: v === NOBODY ? null : Number(v) })}>
              <SelectTrigger id={`${id}-duty`} className="w-full"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value={NOBODY}>{t('teams.nobody')}</SelectItem>
                {d.members.map((m) => <SelectItem key={m.user_id} value={String(m.user_id)}>{personName(m)}</SelectItem>)}
              </SelectContent>
            </Select>
          </div>
          <PeopleField label={t('teams.field.leader')} chosen={d.leader ? [d.leader] : []} onPick={(p) => set({ leader: p })} onRemove={() => set({ leader: null })} />
          <PeopleField label={t('teams.field.manager')} chosen={d.manager ? [d.manager] : []} onPick={(p) => set({ manager: p })} onRemove={() => set({ manager: null })} />
        </Section>

        <Section title={t('teams.section.schedule')}>
          <p className="text-xs text-muted">{t('teams.schedule.hint')}</p>
          <ul className="space-y-2">
            {WEEKDAYS.map((day) => {
              const name = t(`teams.weekday.${day}`)
              const slot = d.schedule.find((s) => s.weekday === day)
              return (
                <li key={day} className="flex flex-wrap items-center gap-2">
                  <span className="w-24 text-sm">{name}</span>
                  {SLOTS.map(([key, when]) => (
                    <Select
                      key={key} value={String(slot?.[key] ?? NOBODY)}
                      onValueChange={(v) => set({ schedule: setSlot(d.schedule, day, key, v === NOBODY ? null : Number(v)) })}
                    >
                      <SelectTrigger size="sm" aria-label={`${name}, ${t(`teams.when.${when}`)}`} className="min-w-44 flex-1"><SelectValue /></SelectTrigger>
                      <SelectContent>
                        <SelectItem value={NOBODY}>{`${t(`teams.when.${when}`)}: ${t('teams.schedule.fallback')}`}</SelectItem>
                        {d.members.map((m) => <SelectItem key={m.user_id} value={String(m.user_id)}>{`${t(`teams.when.${when}`)}: ${personName(m)}`}</SelectItem>)}
                      </SelectContent>
                    </Select>
                  ))}
                </li>
              )
            })}
          </ul>
        </Section>

        <Section title={t('teams.section.gets')}>
          <p className="text-xs text-muted">{t('teams.gets.hint')}</p>
          {options.isError && <p role="alert" className="text-xs text-critical">{tf('teams.options.unavailable', { message: options.error.message })}</p>}
          {d.rules.length > 0 && (
            <ul className="space-y-2">
              {d.rules.map((r, i) => {
                const row = tf('scope.row', { n: i + 1 })
                return (
                  <li key={i} className="flex flex-wrap items-center gap-2">
                    <Select value={r.building_code ?? ALL} onValueChange={(v) => setRule(i, { building_code: v === ALL ? null : v })}>
                      <SelectTrigger size="sm" aria-label={`${t('scope.building')}, ${row}`} className="min-w-40"><SelectValue /></SelectTrigger>
                      <SelectContent>
                        <SelectItem value={ALL}>{t('scope.allBuildings')}</SelectItem>
                        {buildings.map((b) => <SelectItem key={b} value={b}>{buildingLabel(b, buildingNames)}</SelectItem>)}
                      </SelectContent>
                    </Select>
                    <Select value={r.system_type_code ?? ALL} onValueChange={(v) => setRule(i, { system_type_code: v === ALL ? null : v })}>
                      <SelectTrigger size="sm" aria-label={`${t('scope.system')}, ${row}`} className="min-w-36"><SelectValue /></SelectTrigger>
                      <SelectContent>
                        <SelectItem value={ALL}>{t('scope.allSystems')}</SelectItem>
                        {systems.map((c) => <SelectItem key={c} value={c}>{systemLabel(c)}</SelectItem>)}
                      </SelectContent>
                    </Select>
                    <Select value={r.min_severity} onValueChange={(v) => setRule(i, { min_severity: v as TeamRule['min_severity'] })}>
                      <SelectTrigger size="sm" aria-label={`${t('teams.field.minSeverity')}, ${row}`} className="min-w-40"><SelectValue /></SelectTrigger>
                      <SelectContent>{SEVERITIES.map((s) => <SelectItem key={s} value={s}>{t(`teams.severity.${s}`)}</SelectItem>)}</SelectContent>
                    </Select>
                    <Select value={r.when} onValueChange={(v) => setRule(i, { when: v as TeamRule['when'] })}>
                      <SelectTrigger size="sm" aria-label={`${t('teams.field.when')}, ${row}`} className="min-w-40"><SelectValue /></SelectTrigger>
                      <SelectContent>{WHEN.map((w) => <SelectItem key={w} value={w}>{t(`teams.when.${w}`)}</SelectItem>)}</SelectContent>
                    </Select>
                    <Button type="button" variant="ghost" size="icon-sm" aria-label={`${t('teams.rule.remove')}, ${row}`} onClick={() => set({ rules: d.rules.filter((_, k) => k !== i) })}>
                      <Trash2 aria-hidden />
                    </Button>
                  </li>
                )
              })}
            </ul>
          )}
          {/* tabIndex lets the submit handler move focus to the error. */}
          {message(errors.rules) && <p role="alert" tabIndex={-1} aria-invalid className="text-xs text-critical">{message(errors.rules)}</p>}
          <Button
            type="button" variant="outline" size="sm" disabled={d.rules.length >= LIMITS.rules}
            onClick={() => set({ rules: [...d.rules, { building_code: buildings[0] ?? null, system_type_code: null, min_severity: 'warning', when: 'always' }] })}
          >
            <Plus aria-hidden />
            {t('teams.rule.add')}
          </Button>
        </Section>

        <Section title={t('teams.section.time')}>
          <div className="grid gap-3 sm:grid-cols-3">
            {(['urgent', 'normal', 'low'] as const).map((k) => {
              const f = fieldAria(`${id}-${k}`, message(errors[k]))
              return (
                <div key={k} className="space-y-1.5">
                  <Label htmlFor={`${id}-${k}`}>{t(`teams.field.${k}`)}</Label>
                  <Input {...f.aria} name={`${k}-hours`} type="number" inputMode="numeric" min={1} max={LIMITS.hours} autoComplete="off" value={d[k]} onChange={(e) => set({ [k]: e.target.value })} />
                  {f.note}
                </div>
              )
            })}
          </div>
          <div className="space-y-1.5">
            <Label htmlFor={`${id}-escalate`}>{t('teams.field.escalate')}</Label>
            <Input {...escalate.aria} name="escalate-after-hours" type="number" inputMode="numeric" min={0} max={LIMITS.hours} autoComplete="off" value={d.escalate} onChange={(e) => set({ escalate: e.target.value })} />
            {escalate.note}
          </div>
        </Section>

        <div className="space-y-1.5 border-t border-border pt-4">
          <label className="flex items-center gap-2 text-sm font-medium">
            <Checkbox checked={d.isDefault} disabled={base?.is_default} onChange={(e) => set({ isDefault: e.target.checked })} aria-describedby={`${id}-default`} />
            {t('teams.field.default')}
          </label>
          <p id={`${id}-default`} className="text-xs text-muted">{base?.is_default ? t('teams.field.default.locked') : t('teams.field.default.hint')}</p>
        </div>
        <div className="space-y-1.5">
          <Label htmlFor={`${id}-notes`}>{t('teams.field.notes')}</Label>
          <Textarea {...notes.aria} name="notes" value={d.notes} onChange={(e) => set({ notes: e.target.value })} />
          {notes.note}
        </div>

        <div className="sticky bottom-0 -mx-4 flex flex-wrap items-center justify-between gap-2 border-t border-border bg-background p-4">
          <span role="status" className="text-sm text-muted">{dirty ? t('admin.dirty') : ''}</span>
          <div className="flex flex-wrap gap-2">
            {team && (
              <Button type="button" variant="outline" disabled={pending} onClick={() => setAsking('delete')}>{t('teams.action.delete')}</Button>
            )}
            <Button type="button" variant="outline" disabled={pending} onClick={onCancel}>{t('admin.confirm.cancel')}</Button>
            <DisabledReason reason={team && !dirty ? t('teams.noChanges') : undefined}>
              <Button type="submit" disabled={pending || (!!team && !dirty)} aria-busy={pending}>
                {pending && <Loader2 className="animate-spin motion-reduce:animate-none" aria-hidden />}
                {team ? t('teams.action.save') : t('teams.action.create')}
              </Button>
            </DisabledReason>
          </div>
        </div>
      </form>

      {team && (
        <>
          <RoleQuestionDialog
            open={asking === 'save'}
            pending={update.isPending}
            title={tf('teams.removeRole.title', { role: base?.role_name ?? '' })}
            body={tf('teams.removeRole.body', { role: base?.role_name ?? '', names: losing.map(personName).join(', ') })}
            keepLabel={t('teams.removeRole.keep')}
            removeLabel={t('teams.removeRole.remove')}
            removeDenied={noUsers}
            onCancel={() => setAsking(undefined)}
            onChoose={save}
          />
          <RoleQuestionDialog
            open={asking === 'delete'}
            pending={del.isPending}
            destructive
            title={tf('teams.delete.title', { name: team.name })}
            body={team.members.length ? tf('teams.delete.body.members', { role: team.role_name, names: team.members.map(personName).join(', ') }) : t('teams.delete.body')}
            keepLabel={team.members.length ? t('teams.delete.keepRole') : t('teams.action.delete')}
            removeLabel={team.members.length ? t('teams.delete.removeRole') : undefined}
            removeDenied={noUsers}
            onCancel={() => setAsking(undefined)}
            // mutateAsync: the deleted team leaves the list and unmounts this form, which would skip mutate() callbacks.
            onChoose={(removeRole) => void del.mutateAsync({ id: team.team_id, name: team.name, removeRole }).then(onDeleted, () => setAsking(undefined))}
          />
        </>
      )}
    </>
  )
}
