import { Lock } from 'lucide-react'
import type { Role } from '@/api/normalize'
import type { Column } from '@/components/data/DataTable'
import { formatNumber } from '@/lib/format'
import { t, tf } from '@/lib/i18n'
import { ScopeSummary } from './ScopeSummary'

/** `totalPermissions` is the size of the server catalogue ("12 of 17"). Columns hidden on narrow screens are all in the drawer. */
export const roleColumns = (totalPermissions: number): Column<Role>[] => [
  {
    key: 'name',
    primary: true,
    header: t('roles.col.name'),
    className: 'min-w-48',
    cell: (r) => (
      <span className="flex items-center gap-2">
        <span className="truncate font-medium" title={r.name}>{r.name}</span>
        {r.isSystem && (
          <span className="inline-flex shrink-0 items-center gap-1 text-xs text-muted" title={t('roles.type.system.hint')}>
            <Lock className="size-3" aria-hidden />
            {t('roles.type.system')}
          </span>
        )}
      </span>
    ),
  },
  {
    key: 'description',
    header: t('roles.col.description'),
    hideBelow: 'md',
    className: 'w-full max-w-0 min-w-48',
    cell: (r) => <span className="block truncate text-muted" title={r.description ?? undefined}>{r.description ?? t('common.dash')}</span>,
  },
  {
    key: 'permissions',
    header: t('roles.col.permissions'),
    className: 'text-end',
    cell: (r) => tf('roles.perm.count', { n: formatNumber(r.permissionCodes.length), total: formatNumber(totalPermissions) }),
  },
  { key: 'scope', header: t('roles.col.scope'), hideBelow: 'lg', cell: (r) => <ScopeSummary scopes={r.scopes} /> },
]
