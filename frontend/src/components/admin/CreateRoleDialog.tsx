import { Loader2 } from 'lucide-react'
import { useId, useState } from 'react'
import { useCreateRole } from '@/api/hooks/useRoles'
import type { Role } from '@/api/normalize'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'
import { t, tf } from '@/lib/i18n'

const NAME_MAX = 100
const DESC_MAX = 500

function Form({ onCreated, onCancel }: { onCreated: (r: Role) => void; onCancel: () => void }) {
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [touched, setTouched] = useState(false)
  const m = useCreateRole()
  const id = useId()
  const nameError = !name.trim() ? t('roles.field.nameRequired') : name.trim().length > NAME_MAX ? tf('roles.field.tooLong', { max: NAME_MAX }) : undefined
  const descError = description.length > DESC_MAX ? tf('roles.field.tooLong', { max: DESC_MAX }) : undefined

  const submit = (e: React.FormEvent) => {
    e.preventDefault()
    setTouched(true)
    if (nameError || descError) return
    m.mutate({ name: name.trim(), description: description.trim() || undefined }, { onSuccess: onCreated })
  }
  return (
    <form onSubmit={submit} noValidate className="grid gap-4">
      <div className="space-y-1.5">
        <Label htmlFor={`${id}-name`}>{t('roles.field.name')}</Label>
        <Input id={`${id}-name`} value={name} onChange={(e) => setName(e.target.value)} aria-invalid={touched && !!nameError} aria-describedby={`${id}-name-hint`} autoFocus />
        <p id={`${id}-name-hint`} className={touched && nameError ? 'text-xs text-critical' : 'text-xs text-muted'}>{touched && nameError ? nameError : t('roles.field.name.hint')}</p>
      </div>
      <div className="space-y-1.5">
        <Label htmlFor={`${id}-desc`}>{t('roles.field.description')}</Label>
        <Textarea id={`${id}-desc`} value={description} onChange={(e) => setDescription(e.target.value)} aria-invalid={!!descError} aria-describedby={`${id}-desc-hint`} />
        <p id={`${id}-desc-hint`} className={descError ? 'text-xs text-critical' : 'text-xs text-muted'}>{descError ?? t('roles.field.description.hint')}</p>
      </div>
      <DialogFooter>
        <Button type="button" variant="outline" onClick={onCancel} disabled={m.isPending}>{t('admin.confirm.cancel')}</Button>
        <Button type="submit" disabled={m.isPending} aria-busy={m.isPending}>
          {m.isPending && <Loader2 className="animate-spin motion-reduce:animate-none" aria-hidden />}
          {t('admin.action.createRole')}
        </Button>
      </DialogFooter>
    </form>
  )
}

/** Creates an EMPTY non-system role; the caller opens its drawer to set permissions and scope. */
export function CreateRoleDialog({ open, onOpenChange, onCreated }: { open: boolean; onOpenChange: (o: boolean) => void; onCreated: (r: Role) => void }) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{t('roles.create.title')}</DialogTitle>
          <DialogDescription>{t('roles.create.body')}</DialogDescription>
        </DialogHeader>
        {open && <Form onCreated={(r) => { onOpenChange(false); onCreated(r) }} onCancel={() => onOpenChange(false)} />}
      </DialogContent>
    </Dialog>
  )
}
