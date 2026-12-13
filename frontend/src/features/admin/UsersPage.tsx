import { MailWarning, UserPlus, X } from 'lucide-react'
import { usePermissions } from '@/api/hooks/usePermissions'
import { DisabledReason } from '@/components/admin/DisabledReason'
import { useState } from 'react'
import { useAdminUsers, useUserStatusCounts } from '@/api/hooks/useAdminUsers'
import { useMe } from '@/api/hooks/useMe'
import { USER_STATUSES, type AdminUser } from '@/api/normalize'
import { AdminPanel, type EmptyCopy } from '@/components/admin/AdminPanel'
import { InviteDialog } from '@/components/admin/InviteDialog'
import { UserActionDialogs } from '@/components/admin/UserActionDialogs'
import { UserDrawer } from '@/components/admin/UserDrawer'
import { userColumns } from '@/components/admin/userColumns'
import { USER_STATUS_ICON } from '@/components/admin/userStatusIcon'
import { useUserActions } from '@/components/admin/useUserActions'
import { DataTable } from '@/components/data/DataTable'
import { TablePagination } from '@/components/data/TablePagination'
import { FilterBar } from '@/components/filters/FilterBar'
import { SearchInput } from '@/components/filters/SearchInput'
import { StatusChips } from '@/components/filters/StatusChips'
import { Button } from '@/components/ui/button'
import { PageHeader } from '@/components/ui/PageHeader'
import { Switch } from '@/components/ui/switch'
import { formatNumber } from '@/lib/format'
import { t, tf } from '@/lib/i18n'
import { PAGE_SIZES, useUserParams } from './useUserParams'

export function UsersPage() {
  const { filters, userId, tab, compact, active, update, clearFilters } = useUserParams()
  const me = useMe().data?.user_id
  const q = useAdminUsers(filters)
  const counts = useUserStatusCounts(filters.q)
  const denied = usePermissions().denyReason('users.manage')
  const data = q.data
  const [lastOpened, setLastOpened] = useState<number>()
  const [inviting, setInviting] = useState(false)
  const [mailFailed, setMailFailed] = useState<string>()

  const restoreFocus = () => {
    const el = document.querySelector<HTMLElement>(`tr[data-row-key="${lastOpened}"] button`)
    el?.focus()
    return !!el
  }
  const actions = useUserActions({
    onEditAccess: (u) => { setLastOpened(u.id); update({ user: u.id, tab: 'access' }) },
    onDeleted: (u) => { if (u.id === userId) update({ user: null }) },
  })
  const onAction = (kind: Parameters<typeof actions.run>[0], u: AdminUser) => { setLastOpened(u.id); actions.run(kind, u) }
  const columns = userColumns(me, onAction)

  const total = data?.total ?? 0
  const countText = data ? tf(total === 1 ? 'users.count.one' : 'users.count.other', { n: formatNumber(total) }) : ''
  const clear = <Button variant="outline" size="sm" onClick={clearFilters}>{t('filter.clear')}</Button>
  const empty: EmptyCopy | undefined = !data ? undefined
    : total === 0
      ? active
        ? { title: t('users.empty.filtered.title'), body: t('users.empty.filtered.body'), action: clear }
        : { title: t('users.empty.title'), body: t('users.empty.body'), action: <Button size="sm" disabled={!!denied} onClick={() => setInviting(true)}>{t('admin.action.invite')}</Button> }
      : data.items.length === 0
        ? { title: t('users.empty.page.title'), body: t('users.empty.page.body'), action: <Button variant="outline" size="sm" onClick={() => update({ offset: 0 })}>{t('table.firstPage')}</Button> }
        : undefined

  return (
    <div className="space-y-4">
      <PageHeader
        title={t('page.users.title')}
        mockModule="users"
        actions={<DisabledReason reason={denied}><Button disabled={!!denied} onClick={() => setInviting(true)}><UserPlus aria-hidden />{t('admin.action.invite')}</Button></DisabledReason>}
      />

      <FilterBar
        active={active}
        onClear={clearFilters}
        trailing={
          <label className="flex items-center gap-2 text-sm text-muted">
            <Switch checked={compact} onCheckedChange={(c) => update({ compact: c })} />
            {t('table.density')}
          </label>
        }
      >
        <StatusChips
          label={t('users.status.label')}
          value={filters.status}
          onChange={(status) => update({ status })}
          chips={USER_STATUSES.map((s) => ({ value: s, label: t(`user.status.${s}`), count: counts[s], icon: USER_STATUS_ICON[s] }))}
        />
        <SearchInput value={filters.q} onChange={(v) => update({ q: v })} label={t('users.search.label')} placeholder={t('users.search.placeholder')} />
      </FilterBar>

      {mailFailed && (
        <div role="alert" className="flex items-start gap-3 rounded-md border border-warning bg-warning-bg p-3 text-sm text-warning">
          <MailWarning className="mt-0.5 size-4 shrink-0" aria-hidden />
          <div className="flex-1">
            <p className="font-medium">{t('users.invite.emailFail.title')}</p>
            <p>{t('users.invite.emailFail.body')}</p>
            <Button variant="outline" size="sm" className="mt-2" onClick={() => { update({ q: mailFailed, status: 'pending' }); setMailFailed(undefined) }}>
              {t('users.invite.emailFail.show')}
            </Button>
          </div>
          <Button variant="ghost" size="icon-sm" aria-label={t('drawer.close')} onClick={() => setMailFailed(undefined)}><X aria-hidden /></Button>
        </div>
      )}

      <p className="sr-only" aria-live="polite" role="status">{q.isFetching ? '' : countText}</p>
      <AdminPanel pending={q.isPending} error={q.error} hasData={!!data} empty={empty} columns={columns.length} onRetry={() => void q.refetch()}>
        {data && (
          <>
            <DataTable
              label={t('users.table.label')}
              columns={columns}
              rows={data.items}
              rowKey={(u) => u.id}
              onRowOpen={(u) => { setLastOpened(u.id); update({ user: u.id }) }}
              selectedKey={userId}
              compact={compact}
              busy={q.isPlaceholderData}
            />
            <TablePagination offset={filters.offset} limit={filters.limit} shown={data.items.length} total={total} pageSizes={PAGE_SIZES} onChange={(next) => update(next)} />
          </>
        )}
      </AdminPanel>

      <InviteDialog open={inviting} onOpenChange={setInviting} onEmailFailed={setMailFailed} />
      <UserActionDialogs actions={actions} onCloseFocus={restoreFocus} />
      <UserDrawer
        id={userId}
        preview={data?.items.find((u) => u.id === userId)}
        tab={tab}
        onTab={(next) => update({ tab: next })}
        meId={me}
        onAction={onAction}
        onClose={() => update({ user: null })}
        onCloseFocus={restoreFocus}
      />
    </div>
  )
}
