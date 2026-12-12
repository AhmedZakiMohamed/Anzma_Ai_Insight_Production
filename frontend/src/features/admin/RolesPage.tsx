import { Plus } from 'lucide-react'
import { usePermissions } from '@/api/hooks/usePermissions'
import { DisabledReason } from '@/components/admin/DisabledReason'
import { useMemo, useRef, useState } from 'react'
import { useRoles } from '@/api/hooks/useRoles'
import { AdminPanel } from '@/components/admin/AdminPanel'
import { CreateRoleDialog } from '@/components/admin/CreateRoleDialog'
import { RoleDrawer } from '@/components/admin/RoleDrawer'
import { roleColumns } from '@/components/admin/roleColumns'
import { DataTable } from '@/components/data/DataTable'
import { Button } from '@/components/ui/button'
import { PageHeader } from '@/components/ui/PageHeader'
import { formatNumber } from '@/lib/format'
import { t, tf } from '@/lib/i18n'
import { useDrawerParam } from './useDrawerParam'

export function RolesPage() {
  const [roleId, openRole] = useDrawerParam('role')
  const [creating, setCreating] = useState(false)
  const q = useRoles()
  const denied = usePermissions().denyReason('roles.manage')
  const data = q.data
  const lastOpened = useRef<number | undefined>(undefined)
  const columns = useMemo(() => roleColumns(data?.catalogue.length ?? 0), [data?.catalogue.length])

  const n = data?.roles.length ?? 0
  const countText = data ? tf(n === 1 ? 'roles.count.one' : 'roles.count.other', { n: formatNumber(n) }) : ''
  const restoreFocus = () => {
    const el = document.querySelector<HTMLElement>(`tr[data-row-key="${lastOpened.current}"] button`)
    el?.focus()
    return !!el
  }

  return (
    <div className="space-y-4">
      <PageHeader
        title={t('page.roles.title')}
        mockModule="roles"
        actions={
          <DisabledReason reason={denied}>
            <Button disabled={!!denied} onClick={() => setCreating(true)}>
              <Plus aria-hidden />
              {t('admin.action.createRole')}
            </Button>
          </DisabledReason>
        }
      />
      <p className="sr-only" aria-live="polite" role="status">{q.isFetching ? '' : countText}</p>
      <AdminPanel
        pending={q.isPending}
        error={q.error}
        hasData={!!data}
        empty={data && n === 0 ? { title: t('roles.empty.title'), body: t('roles.empty.body') } : undefined}
        columns={columns.length}
        onRetry={() => void q.refetch()}
      >
        {data && (
          <DataTable
            label={t('roles.table.label')}
            columns={columns}
            rows={data.roles}
            rowKey={(r) => r.id}
            onRowOpen={(r) => { lastOpened.current = r.id; openRole(r.id) }}
            selectedKey={roleId}
            busy={q.isFetching && !q.isPending}
          />
        )}
      </AdminPanel>

      <CreateRoleDialog
        open={creating}
        onOpenChange={setCreating}
        onCreated={(r) => { lastOpened.current = r.id; openRole(r.id) }}
      />
      <RoleDrawer
        id={roleId}
        role={data?.roles.find((r) => r.id === roleId)}
        catalogue={data?.catalogue ?? []}
        settled={!!data && !q.isFetching}
        onClose={() => openRole(null)}
        onCloseFocus={restoreFocus}
      />
    </div>
  )
}
