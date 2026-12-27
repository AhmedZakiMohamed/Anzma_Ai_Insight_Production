import { Loader2, Play, ShieldAlert } from 'lucide-react'
import { useState } from 'react'
import { usePermissions } from '@/api/hooks/usePermissions'
import { connectionErrorMessage, useTestConnection } from '@/api/hooks/useBmsConnections'
import type { BmsConnection, ConnectionTest } from '@/api/models/bmsConnections'
import { EmptyState } from '@/components/states'
import { Button } from '@/components/ui/button'
import { RelativeTime } from '@/components/ui/RelativeTime'
import { t, tDynamic } from '@/lib/i18n'
import { cn } from '@/lib/utils'
import { ConnectionStatusPill } from './ConnectionStatusPill'
import { testAction } from './connectionLogic'
import { TestResult } from './TestResult'

/** Test button + latest result + history. The test runs on the server through the connector runtime; the browser only asks for it. */
export function TestPanel({ connection }: { connection: BmsConnection }) {
  const { can, denyReason } = usePermissions()
  const run = useTestConnection()
  const [picked, setPicked] = useState<number | null>(null)
  const history: ConnectionTest[] = connection.history ?? (connection.last_test ? [connection.last_test] : [])
  const shown = history.find((h) => h.test_id === picked) ?? connection.last_test
  const action = testAction(connection, can('connectors.test'))
  const err = run.error
  return (
    <section className="space-y-4" aria-labelledby="conn-test-h">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 id="conn-test-h" className="text-base font-semibold">{t('conn.test.title')}</h2>
          <p className="text-sm text-muted">{t('conn.test.lastSuccess')}: <RelativeTime iso={connection.last_success_at} /></p>
        </div>
        <Button
          disabled={action !== 'test' || run.isPending}
          title={action === 'none' ? denyReason('connectors.test') : action === 'blocked' ? connection.test_blocked?.message : undefined}
          onClick={() => { setPicked(null); run.mutate(connection.connection_id) }}
        >
          {run.isPending ? <Loader2 className="animate-spin" aria-hidden /> : <Play aria-hidden />}
          {run.isPending ? t('conn.test.running') : connection.last_test ? t('conn.test.again') : t('conn.test.run')}
        </Button>
      </div>

      <p className="text-sm text-muted" aria-live="polite">{run.isPending ? t('conn.test.runningHint') : t('conn.test.bounded')}</p>

      {action === 'blocked' && connection.test_blocked && (
        <div role="status" className="flex items-start gap-2 rounded-md border border-warning bg-warning-bg p-3 text-sm text-warning">
          <ShieldAlert className="mt-0.5 size-4 shrink-0" aria-hidden />
          <span>{connection.test_blocked.message}</span>
        </div>
      )}
      {err && (
        <div role="alert" className="rounded-md border border-critical bg-critical-bg p-3 text-sm text-critical">
          {tDynamic(`conn.error.${err.code}`, 'conn.error.unknown') === t('conn.error.unknown') && err.message ? err.message : connectionErrorMessage(err)}
        </div>
      )}

      {shown ? <TestResult test={shown} /> : (
        <EmptyState title={t('conn.test.none.title')} body={t('conn.test.none.body')} />
      )}

      {history.length > 1 && (
        <div className="space-y-2">
          <h3 className="text-sm font-semibold">{t('conn.history.title')}</h3>
          <ul className="divide-y divide-border rounded-md border border-border bg-surface">
            {history.map((h) => (
              <li key={h.test_id}>
                <button
                  type="button"
                  onClick={() => setPicked(h.test_id)}
                  aria-current={h.test_id === shown?.test_id ? 'true' : undefined}
                  className={cn('flex w-full flex-wrap items-center justify-between gap-2 px-3 py-2 text-start text-sm hover:bg-surface-2 focus-visible:outline-2 focus-visible:outline-primary', h.test_id === shown?.test_id && 'bg-surface-2')}
                >
                  <span className="flex items-center gap-2"><ConnectionStatusPill status={h.status} /><RelativeTime iso={h.tested_at} /></span>
                  <span className="text-xs text-muted" dir="ltr">{h.duration_ms} ms</span>
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  )
}
