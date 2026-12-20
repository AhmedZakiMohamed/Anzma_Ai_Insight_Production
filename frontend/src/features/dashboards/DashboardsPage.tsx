import { Ellipsis, Plus, Users } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate } from 'react-router'
import { useDashboards, useDeleteDashboard, useSetDefaultDashboard } from '@/api/hooks/useDashboards'
import { usePermissions } from '@/api/hooks/usePermissions'
import { isOwned, type DashboardInfo } from '@/api/normalize'
import { AdminConfirmDialog } from '@/components/admin/AdminConfirmDialog'
import { DisabledReason } from '@/components/admin/DisabledReason'
import { DashboardFormDialog } from '@/components/dashboard/DashboardFormDialog'
import { ShareDialog } from '@/components/dashboard/ShareDialog'
import { dashboardPath } from '@/components/dashboard/dashboardPath'
import { EmptyState, TableSkeleton } from '@/components/states'
import { Button } from '@/components/ui/button'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { PageHeader } from '@/components/ui/PageHeader'
import { RelativeTime } from '@/components/ui/RelativeTime'
import { QueryError } from '@/features/overview/QueryError'
import { t, tf } from '@/lib/i18n'
import { usePageTitle } from '@/lib/usePageTitle'

/** Workspace: the dashboards you own (create, open, rename, duplicate, share, set default, delete) and the ones shared with you (open, save as your copy, set as your default). */
export function DashboardsPage() {
  usePageTitle(t('dashboards.page.title'))
  const navigate = useNavigate()
  const list = useDashboards()
  const setDefault = useSetDefaultDashboard()
  const remove = useDeleteDashboard()
  const perms = usePermissions()
  const noPermission = perms.denyReason('dashboard.customize')
  const canShare = perms.can('dashboard.share')
  const [sharing, setSharing] = useState<DashboardInfo | null>(null)
  const [creating, setCreating] = useState(false)
  const [renaming, setRenaming] = useState<DashboardInfo | null>(null)
  const [duplicating, setDuplicating] = useState<DashboardInfo | null>(null)
  const [deleting, setDeleting] = useState<DashboardInfo | null>(null)
  const data = list.data
  const mine = (data?.dashboards ?? []).filter(isOwned)
  const sharedWithMe = (data?.dashboards ?? []).filter((d) => !isOwned(d))
  const full = !!data && mine.length >= data.max   // only dashboards you own count toward the limit
  const createReason = noPermission ?? (full ? tf('dashboards.limit', { max: data!.max }) : undefined)
  // Mirrors the server rule: when the default is deleted, the most recently updated remaining dashboard (highest id on a tie) takes over.
  const successor = deleting?.isDefault
    ? [...mine].filter((d) => d.id !== deleting.id)
        .sort((a, b) => Date.parse(b.updatedAt) - Date.parse(a.updatedAt) || b.id - a.id)[0]
    : undefined
  const baseBody = !deleting?.isDefault ? t('dashboards.delete.body')
    : successor ? tf('dashboards.delete.default.body', { name: deleting.name, next: successor.name })
    : tf('dashboards.delete.default.only', { name: deleting.name })
  // A shared dashboard also says that the people it is shared with lose access at once.
  const deleteBody = deleting && deleting.sharedWithCount > 0
    ? `${tf('dashboards.delete.shared.body', { name: deleting.name, n: deleting.sharedWithCount })}${deleting.isDefault ? ` ${baseBody}` : ''}`
    : baseBody
  const open = (d: DashboardInfo) => navigate(dashboardPath(d.id, data?.defaultId ?? null))

  const renderTable = (rows: DashboardInfo[], defaultId: number | null, shared?: boolean) => (
    <div className="overflow-x-auto rounded-lg border border-border bg-surface">
      <table className="w-full text-sm">
        <caption className="sr-only">{t(shared ? 'dashboards.section.shared' : 'dashboards.section.mine')}</caption>
        <thead>
          <tr className="border-b border-border text-start text-xs text-muted">
            <th scope="col" className="px-3 py-2 text-start font-medium">{t('dashboards.col.name')}</th>
            <th scope="col" className="px-3 py-2 text-start font-medium">{t(shared ? 'dashboards.col.owner' : 'dashboards.col.sharing')}</th>
            {shared && <th scope="col" className="px-3 py-2 text-start font-medium">{t('dashboards.col.access')}</th>}
            <th scope="col" className="px-3 py-2 text-start font-medium">{t('dashboards.col.default')}</th>
            <th scope="col" className="px-3 py-2 text-start font-medium">{t('dashboards.col.updated')}</th>
            <th scope="col" className="w-12 px-3 py-2"><span className="sr-only">{t('dashboards.col.actions')}</span></th>
          </tr>
        </thead>
        <tbody>
          {rows.map((d) => (
            <tr key={d.id} className="border-b border-border last:border-0">
              <td className="px-3 py-2">
                <Link to={dashboardPath(d.id, defaultId)} className="font-medium text-primary hover:underline">{d.name}</Link>
                {d.description && <p className="text-xs text-muted">{d.description}</p>}
              </td>
              <td className="px-3 py-2 text-muted">
                {shared ? d.ownerName : d.sharedWithCount > 0
                  ? <span className="inline-flex items-center gap-1"><Users className="size-3.5" aria-hidden />{tf('dashboards.sharing.count', { n: d.sharedWithCount })}</span>
                  : t('dashboards.sharing.none')}
              </td>
              {shared && <td className="px-3 py-2">{t(d.access === 'edit' ? 'dashboards.access.edit' : 'dashboards.access.view')}</td>}
              <td className="px-3 py-2">
                {d.isDefault && <span className="inline-flex h-5 items-center rounded-sm border border-border-strong bg-surface-2 px-1.5 text-xs text-muted">{t('dashboards.badge.default')}</span>}
              </td>
              <td className="px-3 py-2"><RelativeTime iso={d.updatedAt} /></td>
              <td className="px-3 py-2 text-end">
                <DropdownMenu>
                  <DropdownMenuTrigger asChild>
                    <Button variant="ghost" size="icon-sm" aria-label={tf('dashboards.actions.open', { name: d.name })}><Ellipsis aria-hidden /></Button>
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="end" className="w-60">
                    <DropdownMenuItem onSelect={() => open(d)}>{t('dashboards.action.open')}</DropdownMenuItem>
                    {!shared && <DropdownMenuItem disabled={!!noPermission} onSelect={() => setRenaming(d)}>{t('dashboards.action.rename')}</DropdownMenuItem>}
                    <DropdownMenuItem disabled={!!createReason} onSelect={() => setDuplicating(d)}>{t(shared ? 'dashboards.action.saveCopy' : 'dashboards.action.duplicate')}</DropdownMenuItem>
                    {!shared && canShare && <DropdownMenuItem onSelect={() => setSharing(d)}>{t('dashboards.action.share')}</DropdownMenuItem>}
                    <DropdownMenuItem disabled={(!shared && !!noPermission) || d.isDefault} onSelect={() => setDefault.mutate(d.id)}>{t('dashboards.action.setDefault')}</DropdownMenuItem>
                    {!shared && <><DropdownMenuSeparator /><DropdownMenuItem disabled={!!noPermission} onSelect={() => setDeleting(d)} className="text-critical">{t('dashboards.action.delete')}</DropdownMenuItem></>}
                    {(noPermission ?? (full ? createReason : undefined)) && <p className="px-2 py-1.5 text-xs text-muted">{noPermission ?? createReason}</p>}
                  </DropdownMenuContent>
                </DropdownMenu>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )

  return (
    <div className="space-y-4">
      <PageHeader
        title={t('dashboards.page.title')}
        mockModule="dashboardBuilder"
        subtitle={t('dashboards.page.subtitle')}
        actions={
          <DisabledReason reason={createReason}>
            <Button size="sm" disabled={!!createReason || !data} onClick={() => setCreating(true)}>
              <Plus aria-hidden />
              {t('dashboards.action.new')}
            </Button>
          </DisabledReason>
        }
      />
      {list.isPending ? <TableSkeleton />
        : list.isError ? <QueryError error={list.error} onRetry={() => void list.refetch()} />
        : data!.dashboards.length === 0 ? (
          <div className="rounded-lg border border-border bg-surface">
            <EmptyState title={t('dashboards.empty.title')} body={t('dashboards.empty.body')} />
          </div>
        ) : (
          <>
            <section aria-labelledby="dash-mine" className="space-y-2">
              <h2 id="dash-mine" className="text-sm font-medium">{t('dashboards.section.mine')}</h2>
              {mine.length === 0 ? <p className="rounded-lg border border-border bg-surface px-3 py-3 text-sm text-muted">{t('dashboards.empty.body')}</p>
                : renderTable(mine, data!.defaultId)}
            </section>
            <section aria-labelledby="dash-shared" className="space-y-2">
              <h2 id="dash-shared" className="text-sm font-medium">{t('dashboards.section.shared')}</h2>
              {sharedWithMe.length === 0 ? <p className="rounded-lg border border-border bg-surface px-3 py-3 text-sm text-muted">{t('dashboards.shared.empty')}</p>
                : renderTable(sharedWithMe, data!.defaultId, true)}
            </section>
          </>
        )}

      <DashboardFormDialog open={creating} onOpenChange={setCreating} existing={mine}
        onCreated={(d) => navigate(`${dashboardPath(d.info.id, d.info.isDefault ? d.info.id : null)}?customize=1`)} />
      <DashboardFormDialog open={!!duplicating} onOpenChange={(o) => !o && setDuplicating(null)} existing={mine} duplicate={duplicating ?? undefined}
        onCreated={(d) => navigate(dashboardPath(d.info.id, data?.defaultId ?? null))} />
      <DashboardFormDialog open={!!renaming} onOpenChange={(o) => !o && setRenaming(null)} existing={mine} rename={renaming ?? undefined} />
      <ShareDialog dashboard={sharing} onOpenChange={(o) => !o && setSharing(null)} />
      <AdminConfirmDialog
        open={!!deleting}
        pending={remove.isPending}
        title={tf(deleting && deleting.sharedWithCount > 0 ? 'dashboards.delete.shared.title' : deleting?.isDefault ? 'dashboards.delete.default.title' : 'dashboards.delete.title', { name: deleting?.name ?? '' })}
        body={deleteBody}
        confirmLabel={t('dashboards.action.delete')}
        destructive
        onOpenChange={(o) => !o && setDeleting(null)}
        onConfirm={() => deleting && remove.mutate(deleting.id, { onSuccess: () => setDeleting(null) })}
      />
    </div>
  )
}
