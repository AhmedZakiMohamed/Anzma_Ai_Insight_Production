import { Plus } from 'lucide-react'
import { useMemo, useRef, useState } from 'react'
import { usePermissions } from '@/api/hooks/usePermissions'
import { useTeamOptions, useTeams } from '@/api/hooks/useTeams'
import { AdminPanel } from '@/components/admin/AdminPanel'
import { DisabledReason } from '@/components/admin/DisabledReason'
import { DiscardChangesDialog } from '@/components/admin/DiscardChangesDialog'
import { DataTable } from '@/components/data/DataTable'
import { EmptyState } from '@/components/states'
import { Button } from '@/components/ui/button'
import { PageHeader } from '@/components/ui/PageHeader'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { formatNumber } from '@/lib/format'
import { t, tf } from '@/lib/i18n'
import { useDrawerParam } from '../admin/useDrawerParam'
import { teamColumns } from './teamColumns'
import { TeamForm } from './TeamForm'

export function TeamsPage() {
  const [teamId, openTeam] = useDrawerParam('team')
  const [creating, setCreating] = useState(false)
  const [dirty, setDirty] = useState(false)
  const [asking, setAsking] = useState(false)
  const q = useTeams()
  const data = q.data
  const buildings = useTeamOptions().data?.buildings
  const columns = useMemo(() => teamColumns(new Map(buildings?.map((b) => [b.code, b.name]))), [buildings])
  const lastOpened = useRef<number | undefined>(undefined)

  const team = data?.items.find((x) => x.team_id === teamId)
  const open = creating || teamId !== undefined
  const n = data?.total ?? 0
  const countText = !data ? '' : data.items.length < n
    ? tf('teams.count.partial', { n: formatNumber(data.items.length), total: formatNumber(n) })
    : tf(n === 1 ? 'teams.count.one' : 'teams.count.other', { n: formatNumber(n) })

  const close = () => {
    setDirty(false)
    setAsking(false)
    setCreating(false)
    if (teamId !== undefined) openTeam(null)
  }
  const requestClose = () => (dirty ? setAsking(true) : close())
  const restoreFocus = () => {
    const el = document.querySelector<HTMLElement>(`tr[data-row-key="${lastOpened.current}"] button`)
    el?.focus()
    return !!el
  }
  // A new team needs a role, and choosing one needs users.manage (the server refuses otherwise).
  const denied = usePermissions().denyReason('users.manage') ? t('teams.needsUsersManage') : undefined
  const create = (
    <DisabledReason reason={denied}>
      <Button disabled={!!denied} onClick={() => setCreating(true)}><Plus aria-hidden />{t('teams.action.create')}</Button>
    </DisabledReason>
  )

  return (
    <div className="space-y-4">
      <PageHeader title={t('page.teams.title')} mockModule="teams" subtitle={countText} subtitleHidden actions={create} />
      <p className="sr-only" aria-live="polite" role="status">{q.isFetching ? '' : countText}</p>
      <AdminPanel
        pending={q.isPending}
        error={q.error}
        hasData={!!data}
        empty={data && data.items.length === 0 ? { title: t('teams.empty.title'), body: t('teams.empty.body') } : undefined}
        columns={columns.length}
        onRetry={() => void q.refetch()}
      >
        {data && (
          <DataTable
            label={t('page.teams.title')}
            columns={columns}
            rows={data.items}
            rowKey={(r) => r.team_id}
            onRowOpen={(r) => { lastOpened.current = r.team_id; openTeam(r.team_id) }}
            selectedKey={teamId}
            busy={q.isFetching && !q.isPending}
          />
        )}
      </AdminPanel>

      <Sheet open={open} onOpenChange={(o) => { if (!o) requestClose() }}>
        <SheetContent
          className="w-full overflow-y-auto overscroll-contain sm:max-w-2xl"
          onCloseAutoFocus={(e) => { if (restoreFocus()) e.preventDefault() }}
        >
          <SheetHeader>
            <SheetTitle className="text-xl">{team ? team.name : teamId === undefined ? t('teams.action.create') : t('teams.detail.title')}</SheetTitle>
            <SheetDescription>{t('teams.detail.description')}</SheetDescription>
          </SheetHeader>
          {(team || teamId === undefined) && open && (
            <TeamForm
              key={teamId ?? 'new'}
              team={team}
              onDirty={setDirty}
              onCancel={requestClose}
              // The new team opens so that its warnings are seen.
              onCreated={(created) => { setDirty(false); setCreating(false); lastOpened.current = created.team_id; openTeam(created.team_id) }}
              onDeleted={close}
            />
          )}
          {teamId !== undefined && !team && data && !q.isFetching && (
            <div className="px-4"><EmptyState bare title={t('teams.notFound.title')} body={t('teams.notFound.body')} /></div>
          )}
          <DiscardChangesDialog open={asking} onKeep={() => setAsking(false)} onDiscard={close} />
        </SheetContent>
      </Sheet>
    </div>
  )
}
