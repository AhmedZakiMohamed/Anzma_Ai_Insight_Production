import { Pencil, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router'
import { useConnection, useDeleteConnection } from '@/api/hooks/useBmsConnections'
import { usePermissions } from '@/api/hooks/usePermissions'
import { isForbidden } from '@/api/errors'
import { ErrorState, ForbiddenState, LoadingSkeleton } from '@/components/states'
import { AlertDialog, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from '@/components/ui/alert-dialog'
import { Button } from '@/components/ui/button'
import { t, tf } from '@/lib/i18n'
import { ConnectionStatusPill } from './ConnectionStatusPill'
import { TestPanel } from './TestPanel'

export function ConnectionDetailPage() {
  const { id } = useParams()
  const q = useConnection(id)
  const del = useDeleteConnection()
  const navigate = useNavigate()
  const { can, denyReason } = usePermissions()
  const [confirm, setConfirm] = useState(false)
  if (q.isPending) return <LoadingSkeleton />
  if (q.isError) return isForbidden(q.error) ? <ForbiddenState /> : <ErrorState error={q.error} onRetry={() => void q.refetch()} />
  const c = q.data
  const manage = can('sources.manage')
  const shown = Object.entries(c.values).filter(([, v]) => v !== '')
  return (
    <div className="mx-auto max-w-3xl space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 space-y-1">
          <p className="text-sm"><Link to="/connections" className="text-primary underline-offset-2 hover:underline">{t('conn.title')}</Link></p>
          <div className="flex flex-wrap items-center gap-2"><h1 className="text-xl font-semibold">{c.name}</h1><ConnectionStatusPill status={c.status} /></div>
          <p className="text-sm text-muted">{c.protocol}{c.vendor ? ` · ${c.vendor}` : ''}{c.product_model ? ` · ${c.product_model}` : ''}</p>
        </div>
        <div className="flex gap-2">
          <Button variant="outline" asChild={manage} disabled={!manage} title={denyReason('sources.manage')}>
            {manage ? <Link to={`/connections/${c.connection_id}/edit`}><Pencil aria-hidden />{t('conn.edit')}</Link> : <span><Pencil aria-hidden />{t('conn.edit')}</span>}
          </Button>
          <Button variant="outline" disabled={!manage || del.isPending} title={denyReason('sources.manage')} onClick={() => setConfirm(true)}><Trash2 aria-hidden />{t('conn.delete')}</Button>
        </div>
      </div>

      <section className="rounded-lg border border-border bg-surface p-4" aria-labelledby="conn-cfg-h">
        <h2 id="conn-cfg-h" className="mb-2 text-base font-semibold">{t('conn.config.title')}</h2>
        <dl className="grid gap-x-4 gap-y-1 text-sm sm:grid-cols-[auto_1fr]">
          <dt className="text-muted">{t('conn.field.building')}</dt><dd>{c.building_code ?? t('conn.field.building.none')}</dd>
          {shown.map(([k, v]) => <div key={k} className="contents"><dt className="text-muted">{k}</dt><dd className="break-all" dir="ltr">{typeof v === 'boolean' ? (v ? t('common.yes') : t('common.no')) : String(v)}</dd></div>)}
          {Object.entries(c.secrets).map(([k, has]) => <div key={k} className="contents"><dt className="text-muted">{k}</dt><dd>{has ? t('conn.review.secretKept') : t('conn.review.secretNone')}</dd></div>)}
        </dl>
      </section>

      <div className="rounded-lg border border-border bg-surface p-4"><TestPanel connection={c} /></div>

      <AlertDialog open={confirm} onOpenChange={setConfirm}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{tf('conn.delete.title', { name: c.name })}</AlertDialogTitle>
            <AlertDialogDescription>{t('conn.delete.body')}</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>{t('conn.wizard.cancel')}</AlertDialogCancel>
            <Button variant="destructive" disabled={del.isPending} onClick={() => del.mutate(c.connection_id, { onSuccess: () => navigate('/connections') })}>{t('conn.delete')}</Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  )
}
