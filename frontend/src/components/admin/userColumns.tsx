import type { AdminUser } from '@/api/normalize'
import type { Column } from '@/components/data/DataTable'
import { RelativeTime } from '@/components/ui/RelativeTime'
import { t } from '@/lib/i18n'
import { RoleChips } from './RoleChip'
import { UserActionsMenu } from './UserActionsMenu'
import type { UserActionKind } from './userActions'
import { UserStatusPill } from './UserStatusPill'

export function userColumns(meId: number | undefined, onAction: (k: UserActionKind, u: AdminUser) => void): Column<AdminUser>[] {
  return [
    {
      key: 'user',
      primary: true,
      header: t('users.col.user'),
      className: 'w-full max-w-0 min-w-64',
      cell: (u) => (
        <span className="flex items-baseline gap-2">
          <span className="truncate font-medium" title={u.displayName}>{u.displayName}</span>
          {u.id === meId && <span className="shrink-0 rounded-sm border border-border-strong px-1 text-xs">{t('users.you')}</span>}
          <span className="truncate text-muted" dir="ltr" title={u.email}>{u.email}</span>
        </span>
      ),
    },
    { key: 'status', header: t('users.col.status'), cell: (u) => <UserStatusPill status={u.status} /> },
    {
      key: 'roles',
      header: t('users.col.roles'),
      hideBelow: 'md',
      cell: (u) => (u.roles.length ? <RoleChips names={u.roles.map((r) => r.name)} /> : <span className="text-muted">{t('users.noRoles')}</span>),
    },
    {
      key: 'lastLogin',
      header: t('users.col.lastLogin'),
      hideBelow: 'lg',
      cell: (u) => (u.lastLoginAt ? <RelativeTime iso={u.lastLoginAt} /> : <span className="text-muted">{t('users.never')}</span>),
    },
    {
      key: 'expires',
      header: t('users.col.expires'),
      hideBelow: 'lg',
      cell: (u) =>
        u.expiresAt ? (
          <span>
            {new Date(u.expiresAt).getTime() < Date.now() && <span className="me-1 font-medium">{t('users.expired')}</span>}
            <RelativeTime iso={u.expiresAt} />
          </span>
        ) : (
          <span className="text-muted">{t('common.dash')}</span>
        ),
    },
    { key: 'actions', header: t('users.col.actions'), className: 'w-12 text-end', cell: (u) => <UserActionsMenu user={u} meId={meId} onAction={onAction} /> },
  ]
}
