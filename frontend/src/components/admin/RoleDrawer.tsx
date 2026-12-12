import { Lock, Loader2 } from 'lucide-react'
import { useEffect, useId, useState } from 'react'
import { Link } from 'react-router'
import { useDeleteRole, useScopeOptions, useUpdateRole, type RolePatch } from '@/api/hooks/useRoles'
import { isForbidden } from '@/api/errors'
import type { Permission, Role } from '@/api/normalize'
import { EmptyState } from '@/components/states'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { Textarea } from '@/components/ui/textarea'
import { formatDateTime } from '@/lib/format'
import { t, tf } from '@/lib/i18n'
import { AdminConfirmDialog } from './AdminConfirmDialog'
import { sameScopes, sameSet } from './compare'
import { usePermissions } from '@/api/hooks/usePermissions'
import { DisabledReason } from './DisabledReason'
import { DiscardChangesDialog } from './DiscardChangesDialog'
import { PermissionPicker } from './PermissionPicker'
import { ScopeEditor } from './ScopeEditor'

const NAME_MAX = 100
const DESC_MAX = 500

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="space-y-2">
      <h3 className="text-sm font-medium">{title}</h3>
      {children}
    </section>
  )
}

/** One form, one Save. System roles: only the permissions are editable. */
function RoleEditor({ role, catalogue, onDirty, onClose }: { role: Role; catalogue: Permission[]; onDirty: (d: boolean) => void; onClose: () => void }) {
  const id = useId()
  const [name, setName] = useState(role.name)
  const [description, setDescription] = useState(role.description ?? '')
  const [perms, setPerms] = useState(role.permissionCodes)
  const [scopes, setScopes] = useState(role.scopes)
  const [confirmDelete, setConfirmDelete] = useState(false)
  // The draft the server refused with 403 (e.g. granting what the actor does not hold). Save stays off until the draft changes.
  const [refused, setRefused] = useState<string>()
  const options = useScopeOptions()
  const save = useUpdateRole()
  const del = useDeleteRole()

  const nameChanged = name.trim() !== role.name
  const descChanged = description.trim() !== (role.description ?? '')
  const permsChanged = !sameSet(perms, role.permissionCodes)
  const scopesChanged = !sameScopes(scopes, role.scopes)
  const dirty = permsChanged || (!role.isSystem && (nameChanged || descChanged || scopesChanged))
  useEffect(() => onDirty(dirty), [dirty, onDirty])

  const nameError = role.isSystem ? undefined : !name.trim() ? t('roles.field.nameRequired') : name.trim().length > NAME_MAX ? tf('roles.field.tooLong', { max: NAME_MAX }) : undefined
  const descError = !role.isSystem && description.length > DESC_MAX ? tf('roles.field.tooLong', { max: DESC_MAX }) : undefined
  const draftKey = JSON.stringify([name, description, [...perms].sort(), scopes])
  const denied = usePermissions().denyReason('roles.manage')
  const blocked = !!denied || refused === draftKey

  const revert = () => {
    setName(role.name); setDescription(role.description ?? ''); setPerms(role.permissionCodes); setScopes(role.scopes); setRefused(undefined)
  }
  const submit = () => {
    const patch: RolePatch = {}
    if (permsChanged) patch.permissionCodes = perms
    if (!role.isSystem) {
      if (nameChanged) patch.name = name.trim()
      if (descChanged) patch.description = description.trim() || null
      if (scopesChanged) patch.scopes = scopes
    }
    save.mutate({ id: role.id, patch, label: role.name }, { onError: (e) => { if (isForbidden(e)) setRefused(draftKey) } })
  }

  return (
    <>
      <div className="space-y-5 px-4 pb-4">
        {role.isSystem && (
          <p className="flex items-start gap-2 rounded-md border border-border bg-surface-2 p-3 text-sm">
            <Lock className="mt-0.5 size-4 shrink-0 text-muted" aria-hidden />
            {t('role.system.note')}
          </p>
        )}
        <Section title={t('role.section.details')}>
          <div className="space-y-1.5">
            <Label htmlFor={`${id}-name`}>{t('roles.field.name')}</Label>
            <Input id={`${id}-name`} value={name} disabled={role.isSystem} onChange={(e) => setName(e.target.value)} aria-invalid={!!nameError} aria-describedby={nameError ? `${id}-name-err` : undefined} />
            {nameError && <p id={`${id}-name-err`} className="text-xs text-critical">{nameError}</p>}
          </div>
          <div className="space-y-1.5">
            <Label htmlFor={`${id}-desc`}>{t('roles.field.description')}</Label>
            <Textarea id={`${id}-desc`} value={description} disabled={role.isSystem} onChange={(e) => setDescription(e.target.value)} aria-invalid={!!descError} aria-describedby={descError ? `${id}-desc-err` : undefined} />
            {descError && <p id={`${id}-desc-err`} className="text-xs text-critical">{descError}</p>}
          </div>
          <p className="text-xs text-muted">{t('role.createdAt')}: <time dateTime={role.createdAt} dir="ltr">{formatDateTime(role.createdAt)}</time></p>
        </Section>
        <hr className="border-border" />
        <Section title={t('role.section.permissions')}>
          <p className="text-xs text-muted">{t('role.escalation.hint')}</p>
          <PermissionPicker idPrefix={`${id}-perm`} catalogue={catalogue} value={perms} onChange={setPerms} />
        </Section>
        <hr className="border-border" />
        <Section title={t('role.section.scope')}>
          <ScopeEditor scopes={scopes} onChange={setScopes} options={options.data} optionsError={options.isError} disabled={role.isSystem} />
        </Section>
        <hr className="border-border" />
        <div className="flex flex-wrap items-center gap-2">
          <DisabledReason reason={denied ?? (role.isSystem ? t('role.delete.system') : isForbidden(del.error) ? t('admin.action.forbidden') : undefined)}>
            <Button variant="outline" disabled={!!denied || role.isSystem || isForbidden(del.error)} onClick={() => setConfirmDelete(true)}>
              {t('admin.action.deleteRole')}
            </Button>
          </DisabledReason>
          <Button variant="ghost" asChild>
            <Link to={`/admin/audit?target_type=role&target_id=${role.id}`}>{t('admin.viewAudit')}</Link>
          </Button>
        </div>
      </div>

      <div className="sticky bottom-0 mt-auto flex flex-wrap items-center justify-between gap-2 border-t border-border bg-background p-4">
        <span role="status" className="text-sm text-muted">{dirty ? t('admin.dirty') : ''}</span>
        <div className="flex gap-2">
          <Button variant="outline" disabled={!dirty || save.isPending} onClick={revert}>{t('admin.revert')}</Button>
          <DisabledReason reason={denied ?? (blocked ? t('admin.action.forbidden') : undefined)}>
            <Button disabled={!dirty || !!nameError || !!descError || save.isPending || blocked} aria-busy={save.isPending} onClick={submit}>
              {save.isPending && <Loader2 className="animate-spin motion-reduce:animate-none" aria-hidden />}
              {t('admin.action.saveRole')}
            </Button>
          </DisabledReason>
        </div>
      </div>

      <AdminConfirmDialog
        open={confirmDelete}
        pending={del.isPending}
        destructive
        title={tf('role.delete.title', { name: role.name })}
        body={t('role.delete.body')}
        confirmLabel={t('admin.action.deleteRole')}
        onOpenChange={setConfirmDelete}
        onConfirm={() => del.mutate({ id: role.id, label: role.name }, { onSuccess: () => { setConfirmDelete(false); onClose() }, onError: () => setConfirmDelete(false) })}
      />
    </>
  )
}

/** Role drawer (?role=ID). The role comes from the roles list: the API has no by-id endpoint. Closing with unsaved changes asks first. */
export function RoleDrawer({ id, role, catalogue, settled, onClose, onCloseFocus }: {
  id: number | undefined
  role: Role | undefined
  catalogue: Permission[]
  settled: boolean
  onClose: () => void
  onCloseFocus?: () => boolean
}) {
  const [dirty, setDirty] = useState(false)
  const [asking, setAsking] = useState(false)
  const requestClose = () => (dirty ? setAsking(true) : onClose())
  return (
    <Sheet open={id !== undefined} onOpenChange={(o) => { if (!o) requestClose() }}>
      <SheetContent className="w-full overflow-y-auto sm:max-w-2xl" onCloseAutoFocus={(e) => { if (onCloseFocus?.()) e.preventDefault() }}>
        <SheetHeader>
          <SheetTitle className="text-xl">{role ? role.name : t('role.detail.title')}</SheetTitle>
          <SheetDescription>{role?.isSystem ? t('roles.type.system.hint') : t('role.detail.title')}</SheetDescription>
        </SheetHeader>
        {role && <RoleEditor key={role.id} role={role} catalogue={catalogue} onDirty={setDirty} onClose={() => { setDirty(false); onClose() }} />}
        {!role && settled && <div className="px-4"><EmptyState bare title={t('role.notFound.title')} body={t('role.notFound.body')} /></div>}
        <DiscardChangesDialog open={asking} onKeep={() => setAsking(false)} onDiscard={() => { setAsking(false); setDirty(false); onClose() }} />
      </SheetContent>
    </Sheet>
  )
}
