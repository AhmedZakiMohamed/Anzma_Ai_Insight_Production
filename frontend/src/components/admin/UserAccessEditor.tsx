import { Loader2 } from 'lucide-react'
import { useEffect, useId, useState } from 'react'
import { useSaveAccess, useUserAccess } from '@/api/hooks/useAdminUsers'
import { useRoles, useScopeOptions } from '@/api/hooks/useRoles'
import { isForbidden } from '@/api/errors'
import { useMe } from '@/api/hooks/useMe'
import type { AdminUser, Permission, Role, ScopeOptions, UserAccess } from '@/api/normalize'
import { ErrorState, ForbiddenState, LoadingSkeleton } from '@/components/states'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { t } from '@/lib/i18n'
import { sameNumbers, sameScopes, sameSet } from './compare'
import { usePermissions } from '@/api/hooks/usePermissions'
import { DisabledReason } from './DisabledReason'
import { PermissionChip } from './PermissionChip'
import { PermissionPicker } from './PermissionPicker'
import { ScopeEditor } from './ScopeEditor'
import { ScopeSummary } from './ScopeSummary'

function Section({ title, hint, children }: { title: string; hint?: string; children: React.ReactNode }) {
  return (
    <section className="space-y-2">
      <h3 className="text-sm font-medium">{title}</h3>
      {hint && <p className="text-xs text-muted">{hint}</p>}
      {children}
    </section>
  )
}

function Editor({ user, access, roles, catalogue, options, optionsError, onDirty }: {
  user: AdminUser
  access: UserAccess
  roles: Role[]
  catalogue: Permission[]
  options: ScopeOptions | undefined
  optionsError: boolean
  onDirty: (d: boolean) => void
}) {
  const id = useId()
  const [roleIds, setRoleIds] = useState(access.roleIds)
  const [perms, setPerms] = useState(access.personal.permissionCodes)
  const [scopes, setScopes] = useState(access.personal.scopes)
  const [refused, setRefused] = useState<string>()
  const m = useSaveAccess()

  const dirty = !sameNumbers(roleIds, access.roleIds) || !sameSet(perms, access.personal.permissionCodes) || !sameScopes(scopes, access.personal.scopes)
  useEffect(() => onDirty(dirty), [dirty, onDirty])
  const draftKey = JSON.stringify([[...roleIds].sort(), [...perms].sort(), scopes])
  // The server refuses to change your own access (CANNOT_MODIFY_SELF): block before sending.
  const meId = useMe().data?.user_id
  const denied = usePermissions().denyReason('users.manage') ?? (user.id === meId ? t('users.reason.self') : undefined)
  const blocked = !!denied || refused === draftKey
  const byCode = new Map(catalogue.map((p) => [p.code, p]))

  const revert = () => { setRoleIds(access.roleIds); setPerms(access.personal.permissionCodes); setScopes(access.personal.scopes); setRefused(undefined) }
  const save = () =>
    m.mutate({ id: user.id, label: user.displayName, roleIds, permissionCodes: perms, scopes }, { onError: (e) => { if (isForbidden(e)) setRefused(draftKey) } })

  return (
    <div className="space-y-5">
      <Section title={t('user.access.roles')}>
        {roles.length === 0 && <p className="text-sm text-muted">{t('user.access.rolesEmpty')}</p>}
        <ul className="grid gap-1.5">
          {roles.map((r) => (
            <li key={r.id}>
              <label className="flex cursor-pointer items-start gap-2 text-sm">
                <Checkbox className="mt-0.5" checked={roleIds.includes(r.id)} onChange={(e) => setRoleIds(e.target.checked ? [...roleIds, r.id] : roleIds.filter((x) => x !== r.id))} />
                <span>
                  <span className="font-medium">{r.name}</span>
                  {r.description && <span className="block text-xs text-muted">{r.description}</span>}
                </span>
              </label>
            </li>
          ))}
        </ul>
      </Section>
      <hr className="border-border" />
      <Section title={t('user.access.personal')} hint={t('user.access.personal.hint')}>
        <PermissionPicker idPrefix={`${id}-perm`} catalogue={catalogue} value={perms} onChange={setPerms} />
      </Section>
      <hr className="border-border" />
      <Section title={t('user.access.scopes')}>
        <ScopeEditor scopes={scopes} onChange={setScopes} options={options} optionsError={optionsError} />
      </Section>
      <div className="flex flex-wrap items-center gap-2">
        <DisabledReason reason={denied ?? (blocked ? t('admin.action.forbidden') : undefined)}>
          <Button disabled={!dirty || m.isPending || blocked} aria-busy={m.isPending} onClick={save}>
            {m.isPending && <Loader2 className="animate-spin motion-reduce:animate-none" aria-hidden />}
            {t('admin.action.saveAccess')}
          </Button>
        </DisabledReason>
        <Button variant="outline" disabled={!dirty || m.isPending} onClick={revert}>{t('admin.revert')}</Button>
        <span role="status" className="text-sm text-muted">{dirty ? t('admin.dirty') : ''}</span>
      </div>
      <hr className="border-border" />
      <Section title={t('user.access.effective')} hint={t('user.access.effective.hint')}>
        <div className="space-y-3 rounded-md border border-border bg-surface-2 p-3 text-sm">
          <div className="space-y-1.5">
            <h4 className="text-xs font-medium text-muted">{t('user.access.effective.perms')}</h4>
            {access.effective.permissions.length === 0 ? <p>{t('perm.none')}</p> : (
              <ul className="flex flex-wrap gap-1.5">
                {access.effective.permissions.map((c) => (
                  <li key={c}><PermissionChip code={c} description={byCode.get(c)?.description} sensitive={byCode.get(c)?.sensitive} /></li>
                ))}
              </ul>
            )}
          </div>
          <div className="space-y-1.5">
            <h4 className="text-xs font-medium text-muted">{t('user.access.effective.scopes')}</h4>
            <ScopeSummary scopes={access.effective.scopes} max={50} />
          </div>
        </div>
      </Section>
    </div>
  )
}

/** Access tab: roles + personal extras (saved with PUT) and the read-only effective result. */
export function UserAccessEditor({ user, onDirty }: { user: AdminUser; onDirty: (d: boolean) => void }) {
  const access = useUserAccess(user.id)
  const roles = useRoles()
  const options = useScopeOptions()
  const failed = access.error ?? roles.error
  if (failed) return isForbidden(failed) ? <ForbiddenState message={failed.message} /> : <ErrorState error={failed} onRetry={() => { void access.refetch(); void roles.refetch() }} />
  if (!access.data || !roles.data) return <LoadingSkeleton rows={6} />
  return (
    <Editor
      user={user} access={access.data} roles={roles.data.roles} catalogue={roles.data.catalogue}
      options={options.data} optionsError={options.isError} onDirty={onDirty}
    />
  )
}
