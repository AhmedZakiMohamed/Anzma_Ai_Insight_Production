import { Loader2 } from 'lucide-react'
import { useId, useState } from 'react'
import { useCreateDashboard, useUpdateDashboard } from '@/api/hooks/useDashboards'
import type { DashboardInfo, DashboardView } from '@/api/normalize'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'
import { t, tf } from '@/lib/i18n'

export const NAME_MAX = 80
export const DESC_MAX = 200

type Start = 'blank' | 'role' | `copy:${number}`

/** "Copy of X", or "Copy of X (2)" ... when that name is taken, cut to fit the name limit. */
function copyName(source: string, existing: DashboardInfo[]): string {
  const taken = new Set(existing.map((d) => d.name.toLowerCase()))
  for (let n = 1; ; n++) {
    const suffix = n === 1 ? '' : ` (${n})`
    const name = `${tf('dashboards.duplicate.prefix', { name: source })}`.slice(0, NAME_MAX - suffix.length).trim() + suffix
    if (!taken.has(name.toLowerCase())) return name
  }
}

function Form({ existing, rename, duplicate, onDone, onCancel }: {
  existing: DashboardInfo[]
  /** Set to rename this dashboard instead of creating one. */
  rename?: DashboardInfo
  /** Set to create a copy of this dashboard (name and description are prefilled, the start choice is fixed). */
  duplicate?: DashboardInfo
  onDone: (created?: DashboardView) => void
  onCancel: () => void
}) {
  const [name, setName] = useState(rename?.name ?? (duplicate ? copyName(duplicate.name, existing) : ''))
  const [description, setDescription] = useState(rename?.description ?? duplicate?.description ?? '')
  const [start, setStart] = useState<Start>(duplicate ? `copy:${duplicate.id}` : existing.length === 0 ? 'role' : 'blank')
  const [touched, setTouched] = useState(false)
  const create = useCreateDashboard()
  const update = useUpdateDashboard()
  const m = rename ? update : create
  const id = useId()
  const trimmed = name.trim()
  const nameError = !trimmed ? t('dashboards.field.nameRequired') : trimmed.length > NAME_MAX ? tf('dashboards.field.tooLong', { max: NAME_MAX }) : undefined
  const descError = description.length > DESC_MAX ? tf('dashboards.field.tooLong', { max: DESC_MAX }) : undefined
  const serverError = m.error?.status === 409 ? m.error.message : undefined // the name is already used (case-insensitive)

  const submit = (e: React.FormEvent) => {
    e.preventDefault()
    setTouched(true)
    if (nameError || descError) return
    if (rename) return update.mutate({ id: rename.id, name: trimmed, description }, { onSuccess: () => onDone() })
    create.mutate({
      name: trimmed,
      description: description.trim() || undefined,
      fromRoleDefault: start === 'role',
      copyFrom: start.startsWith('copy:') ? Number(start.slice(5)) : undefined,
    }, { onSuccess: onDone })
  }
  const shownError = touched && nameError ? nameError : serverError
  return (
    <form onSubmit={submit} noValidate className="grid gap-4">
      <div className="space-y-1.5">
        <Label htmlFor={`${id}-name`}>{t('dashboards.field.name')}</Label>
        <Input id={`${id}-name`} value={name} onChange={(e) => { setName(e.target.value); if (m.isError) m.reset() }} maxLength={NAME_MAX + 20}
          aria-invalid={!!shownError} aria-describedby={`${id}-name-hint`} autoFocus />
        <p id={`${id}-name-hint`} role={serverError ? 'alert' : undefined} className={shownError ? 'text-xs text-critical' : 'text-xs text-muted'}>
          {shownError ?? tf('dashboards.field.name.hint', { max: NAME_MAX })}
        </p>
      </div>
      <div className="space-y-1.5">
        <Label htmlFor={`${id}-desc`}>{t('dashboards.field.description')}</Label>
        <Textarea id={`${id}-desc`} value={description} onChange={(e) => setDescription(e.target.value)} aria-invalid={!!descError} aria-describedby={`${id}-desc-hint`} />
        <p id={`${id}-desc-hint`} className={descError ? 'text-xs text-critical' : 'text-xs text-muted'}>{descError ?? t('dashboards.field.description.hint')}</p>
      </div>
      {!rename && !duplicate && (
        <div className="space-y-1.5">
          <Label htmlFor={`${id}-start`}>{t('dashboards.field.start')}</Label>
          <select id={`${id}-start`} value={start} onChange={(e) => setStart(e.target.value as Start)}
            className="h-9 w-full rounded-md border border-border-strong bg-background px-2 text-sm">
            <option value="blank">{t('dashboards.start.blank')}</option>
            <option value="role">{t('dashboards.start.role')}</option>
            {existing.map((d) => <option key={d.id} value={`copy:${d.id}`}>{tf('dashboards.start.copy', { name: d.name })}</option>)}
          </select>
          {existing.length === 0 && <p className="text-xs text-muted">{t('dashboards.start.firstHint')}</p>}
        </div>
      )}
      {m.isError && !serverError && <p role="alert" className="text-sm text-critical">{m.error.message || t('state.error.fallback')}</p>}
      <DialogFooter>
        <Button type="button" variant="outline" onClick={onCancel} disabled={m.isPending}>{t('admin.confirm.cancel')}</Button>
        <Button type="submit" disabled={m.isPending} aria-busy={m.isPending}>
          {m.isPending && <Loader2 className="animate-spin motion-reduce:animate-none" aria-hidden />}
          {rename ? t('dashboards.action.save') : t('dashboards.action.create')}
        </Button>
      </DialogFooter>
    </form>
  )
}

/** Create a dashboard (blank, from the role default, or a copy of one of yours), duplicate one, or rename/describe an existing one. */
export function DashboardFormDialog({ open, onOpenChange, existing, rename, duplicate, onCreated }: {
  open: boolean
  onOpenChange: (o: boolean) => void
  existing: DashboardInfo[]
  rename?: DashboardInfo
  duplicate?: DashboardInfo
  onCreated?: (d: DashboardView) => void
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{rename ? t('dashboards.rename.title') : duplicate ? t('dashboards.duplicate.title') : t('dashboards.create.title')}</DialogTitle>
          <DialogDescription>{rename ? t('dashboards.rename.body') : duplicate ? tf('dashboards.duplicate.body', { name: duplicate.name }) : t('dashboards.create.body')}</DialogDescription>
        </DialogHeader>
        {open && <Form existing={existing} rename={rename} duplicate={duplicate} onCancel={() => onOpenChange(false)}
          onDone={(created) => { onOpenChange(false); if (created) onCreated?.(created) }} />}
      </DialogContent>
    </Dialog>
  )
}
