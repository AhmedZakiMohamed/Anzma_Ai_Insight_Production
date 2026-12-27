import { Plus, Plug } from 'lucide-react'
import { Link } from 'react-router'
import { useConnections } from '@/api/hooks/useBmsConnections'
import { usePermissions } from '@/api/hooks/usePermissions'
import { isForbidden } from '@/api/errors'
import { EmptyState, ErrorState, ForbiddenState, LoadingSkeleton } from '@/components/states'
import { Button } from '@/components/ui/button'
import { RelativeTime } from '@/components/ui/RelativeTime'
import { t } from '@/lib/i18n'
import { ConnectionStatusPill } from './ConnectionStatusPill'

/** Saved connections: status, last test, last success. Creating one starts the guided wizard. */
export function ConnectionsPage() {
  const q = useConnections()
  const { can, denyReason } = usePermissions()
  const manage = can('sources.manage')
  const add = (
    <Button asChild={manage} disabled={!manage} title={denyReason('sources.manage')}>
      {manage ? <Link to="/connections/new"><Plus aria-hidden />{t('conn.new')}</Link> : <span><Plus aria-hidden />{t('conn.new')}</span>}
    </Button>
  )
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div>
          <h1 className="text-xl font-semibold">{t('conn.title')}</h1>
          <p className="text-sm text-muted">{t('conn.subtitle')}</p>
        </div>
        {add}
      </div>
      {q.isPending && <LoadingSkeleton />}
      {q.isError && (isForbidden(q.error) ? <ForbiddenState /> : <ErrorState error={q.error} onRetry={() => void q.refetch()} />)}
      {q.data && q.data.length === 0 && <EmptyState icon={Plug} title={t('conn.empty.title')} body={t('conn.empty.body')} action={manage ? <Button asChild size="sm"><Link to="/connections/new">{t('conn.new')}</Link></Button> : undefined} />}
      {q.data && q.data.length > 0 && (
        <ul className="grid gap-3 md:grid-cols-2" aria-label={t('conn.title')}>
          {q.data.map((c) => (
            <li key={c.connection_id}>
              <Link to={`/connections/${c.connection_id}`} className="block space-y-2 rounded-lg border border-border bg-surface p-4 hover:bg-surface-2 focus-visible:outline-2 focus-visible:outline-primary">
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0"><p className="truncate font-semibold">{c.name}</p><p className="truncate text-xs text-muted">{c.protocol}{c.vendor ? ` · ${c.vendor}` : ''}</p></div>
                  <ConnectionStatusPill status={c.status} />
                </div>
                <dl className="grid grid-cols-2 gap-1 text-xs">
                  <dt className="text-muted">{t('conn.list.lastTest')}</dt><dd><RelativeTime iso={c.last_tested_at} /></dd>
                  <dt className="text-muted">{t('conn.test.lastSuccess')}</dt><dd><RelativeTime iso={c.last_success_at} /></dd>
                  <dt className="text-muted">{t('conn.field.building')}</dt><dd>{c.building_code ?? t('conn.field.building.none')}</dd>
                </dl>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
