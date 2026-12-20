import { Loader2, Search, Trash2, UserRound, Users } from 'lucide-react'
import { useId, useState } from 'react'
import { SHARE_QUERY_MIN, useDashboardGrants, useSaveGrants, useShareTargets, type GrantInput } from '@/api/hooks/useDashboards'
import type { DashboardGrant, DashboardInfo } from '@/api/normalize'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { t, tf } from '@/lib/i18n'

type Row = Pick<DashboardGrant, 'type' | 'targetId' | 'name' | 'email' | 'access'>
const same = (a: Row[], b: Row[]) => a.length === b.length && a.every((x, i) => x.type === b[i].type && x.targetId === b[i].targetId && x.access === b[i].access)

function Body({ dashboard, initial, max, onClose }: { dashboard: DashboardInfo; initial: Row[]; max: number; onClose: () => void }) {
  const [rows, setRows] = useState<Row[]>(initial)
  const [q, setQ] = useState('')
  const id = useId()
  const searching = q.trim().length >= SHARE_QUERY_MIN
  const targets = useShareTargets(q.trim(), true)
  const save = useSaveGrants(dashboard.id)
  const taken = new Set(rows.map((r) => `${r.type}:${r.targetId}`))
  const full = rows.length >= max
  const add = (r: Row) => setRows((p) => [...p, r])
  const found = [
    ...(targets.data?.roles ?? []).map((x): Row => ({ type: 'role', targetId: x.id, name: x.name, email: null, access: 'view' })),
    ...(targets.data?.users ?? []).map((x): Row => ({ type: 'user', targetId: x.id, name: x.name, email: x.email, access: 'view' })),
  ].filter((r) => !taken.has(`${r.type}:${r.targetId}`))
  const dirty = !same(rows, initial)
  const hasEdit = rows.some((r) => r.access === 'edit')
  const submit = () => save.mutate(rows.map((r): GrantInput => ({ type: r.type, targetId: r.targetId, access: r.access })), { onSuccess: onClose })

  return (
    <div className="grid gap-4">
      <div className="space-y-1.5">
        <Label htmlFor={`${id}-q`}>{t('share.search')}</Label>
        <div className="relative">
          <Search className="pointer-events-none absolute start-2 top-2.5 size-4 text-muted" aria-hidden />
          <Input id={`${id}-q`} value={q} onChange={(e) => setQ(e.target.value)} className="ps-8" aria-describedby={`${id}-hint`} maxLength={80} autoComplete="off" />
        </div>
        <p id={`${id}-hint`} className="text-xs text-muted">{t('share.search.hint')}</p>
        <ul aria-label={t('share.search')} className="max-h-40 divide-y divide-border overflow-y-auto rounded-md border border-border">
          {!searching ? <li className="px-3 py-2 text-sm text-muted">{t('share.search.short')}</li>
            : targets.isPending ? <li className="px-3 py-2 text-sm text-muted"><Loader2 className="inline size-4 animate-spin motion-reduce:animate-none" aria-hidden /></li>
            : targets.isError ? <li role="alert" className="px-3 py-2 text-sm text-critical">{targets.error instanceof Error ? targets.error.message : t('share.search.error')}</li>
            : found.length === 0 ? <li className="px-3 py-2 text-sm text-muted">{t('share.search.none')}</li>
            : found.map((r) => (
              <li key={`${r.type}:${r.targetId}`} className="flex items-center justify-between gap-2 px-3 py-1.5 text-sm">
                <span className="flex min-w-0 items-center gap-2">
                  {r.type === 'role' ? <Users className="size-4 shrink-0 text-muted" aria-hidden /> : <UserRound className="size-4 shrink-0 text-muted" aria-hidden />}
                  <span className="min-w-0 truncate">{r.name}<span className="ms-2 text-xs text-muted">{r.email ?? t('share.type.role')}</span></span>
                </span>
                <Button type="button" variant="outline" size="sm" disabled={full} onClick={() => add(r)}>{t('share.add')}<span className="sr-only"> {r.name}</span></Button>
              </li>
            ))}
        </ul>
      </div>

      <div className="space-y-1.5">
        <h3 className="text-sm font-medium">{t('share.recipients')}</h3>
        {rows.length === 0 ? <p className="text-sm text-muted">{t('share.recipients.none')}</p> : (
          <ul className="divide-y divide-border rounded-md border border-border">
            {rows.map((r, i) => (
              <li key={`${r.type}:${r.targetId}`} className="flex items-center justify-between gap-2 px-3 py-1.5 text-sm">
                <span className="flex min-w-0 items-center gap-2">
                  {r.type === 'role' ? <Users className="size-4 shrink-0 text-muted" aria-hidden /> : <UserRound className="size-4 shrink-0 text-muted" aria-hidden />}
                  <span className="min-w-0 truncate">{r.name}<span className="ms-2 text-xs text-muted">{t(r.type === 'role' ? 'share.type.role' : 'share.type.user')}</span></span>
                </span>
                <span className="flex items-center gap-1">
                  <select aria-label={tf('share.access', { name: r.name })} value={r.access}
                    onChange={(e) => setRows((p) => p.map((x, j) => (j === i ? { ...x, access: e.target.value as Row['access'] } : x)))}
                    className="h-8 rounded-md border border-border-strong bg-background px-1.5 text-sm">
                    <option value="view">{t('share.access.view')}</option>
                    <option value="edit">{t('share.access.edit')}</option>
                  </select>
                  <Button type="button" variant="ghost" size="icon-sm" aria-label={tf('share.remove', { name: r.name })} onClick={() => setRows((p) => p.filter((_, j) => j !== i))}><Trash2 aria-hidden /></Button>
                </span>
              </li>
            ))}
          </ul>
        )}
        {full && <p className="text-xs text-muted">{tf('share.limit', { max })}</p>}
        {hasEdit && <p className="text-xs text-muted">{t('share.edit.help')}</p>}
      </div>
      {save.isError && <p role="alert" className="text-sm text-critical">{save.error.message}</p>}
      <DialogFooter>
        <Button type="button" variant="outline" onClick={onClose} disabled={save.isPending}>{t('admin.confirm.cancel')}</Button>
        <Button type="button" disabled={!dirty || save.isPending} aria-busy={save.isPending} onClick={submit}>
          {save.isPending && <Loader2 className="animate-spin motion-reduce:animate-none" aria-hidden />}
          {t('share.save')}
        </Button>
      </DialogFooter>
    </div>
  )
}

/** The owner chooses who else may open (view) or change the layout (edit) of a dashboard: people and roles. Sharing never grants data. */
export function ShareDialog({ dashboard, onOpenChange }: { dashboard: DashboardInfo | null; onOpenChange: (open: boolean) => void }) {
  const grants = useDashboardGrants(dashboard?.id)
  return (
    <Dialog open={!!dashboard} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{tf('share.title', { name: dashboard?.name ?? '' })}</DialogTitle>
          <DialogDescription>{t('share.body')}</DialogDescription>
        </DialogHeader>
        {dashboard && (grants.isPending ? <Loader2 className="mx-auto size-5 animate-spin motion-reduce:animate-none" aria-label={t('state.loading')} />
          : grants.isError ? <p role="alert" className="text-sm text-critical">{t('share.loadError')}</p>
          : <Body dashboard={dashboard} initial={grants.data.grants} max={grants.data.max} onClose={() => onOpenChange(false)} />)}
      </DialogContent>
    </Dialog>
  )
}
