import { Lock } from 'lucide-react'
import type { ConnectionTest } from '@/api/models/bmsConnections'
import { formatDateTime } from '@/lib/format'
import { t, tDynamic } from '@/lib/i18n'
import { cn } from '@/lib/utils'
import { detailLines, isConnected, orderedStages, SUCCESS_MESSAGE, STAGE_TONE, STATUS_TONE } from './connectionLogic'
import { statusLabel, toneStyle } from './statusStyle'

const STAGE_STATUS = { passed: 'conn.stagestatus.passed', warning: 'conn.stagestatus.warning', failed: 'conn.stagestatus.failed', not_applicable: 'conn.stagestatus.not_applicable', not_run: 'conn.stagestatus.not_run' } as const

/** The outcome of one test: overall banner, the eight stages in order (status, result, what to do, safe details, time, duration) and what was NOT tested. */
export function TestResult({ test }: { test: ConnectionTest }) {
  const tone = toneStyle[STATUS_TONE[test.status] ?? 'neutral']
  const Icon = tone.icon
  const failedLabel = test.failed_stage ? tDynamic(`conn.stage.${test.failed_stage}`, 'conn.stage.unknown') : null
  return (
    <div className="space-y-4">
      <div role="status" className={cn('flex items-start gap-3 rounded-md border p-3', tone.box)}>
        <Icon className="mt-0.5 size-5 shrink-0" aria-hidden />
        <div className="min-w-0 space-y-1">
          <p className="font-semibold">{isConnected(test.status) ? SUCCESS_MESSAGE : t(statusLabel[test.status] ?? 'conn.status.untested')}</p>
          {!test.ok && failedLabel && <p className="text-sm">{t('conn.result.failedAt')}: {failedLabel}{test.category ? ` · ${tDynamic(`conn.category.${test.category}`, 'conn.category.unknown')}` : ''}</p>}
          {test.warnings.length > 0 && <p className="text-sm">{t('conn.result.warnings')}: {test.warnings.map((w) => tDynamic(`conn.stage.${w}`, 'conn.stage.unknown')).join(', ')}</p>}
          <p className="text-xs opacity-90" dir="ltr">{test.tested_at ? formatDateTime(test.tested_at) : ''} · {test.duration_ms} ms</p>
        </div>
      </div>

      <ol className="divide-y divide-border rounded-md border border-border bg-surface" aria-label={t('conn.result.stages')}>
        {orderedStages(test).map((s) => {
          const st = toneStyle[STAGE_TONE[s.status] ?? 'neutral']
          const SIcon = st.icon
          const lines = detailLines(s.details)
          return (
            <li key={s.id} className="flex gap-3 p-3">
              <SIcon className={cn('mt-0.5 size-4 shrink-0', s.status === 'passed' ? 'text-ok' : s.status === 'warning' ? 'text-warning' : s.status === 'failed' ? 'text-critical' : 'text-muted')} aria-hidden />
              <div className="min-w-0 flex-1 space-y-1">
                <div className="flex flex-wrap items-baseline justify-between gap-x-3">
                  <p className="font-medium">{tDynamic(`conn.stage.${s.id}`, 'conn.stage.unknown')} <span className="text-xs font-normal text-muted">· {t(STAGE_STATUS[s.status as keyof typeof STAGE_STATUS] ?? 'conn.stagestatus.not_run')}</span></p>
                  {s.duration_ms !== null && <span className="text-xs text-muted" dir="ltr">{s.duration_ms} ms</span>}
                </div>
                {s.message && <p className="text-sm">{s.message}</p>}
                {s.hint && <p className="text-sm text-muted">{t('conn.result.whatToDo')}: {s.hint}</p>}
                {(lines.length > 0 || s.code || s.started_at) && (
                  <details className="text-xs text-muted">
                    <summary className="cursor-pointer select-none">{t('conn.result.technical')}</summary>
                    <ul className="mt-1 space-y-0.5 font-mono" dir="ltr">
                      {s.code && <li>code: {s.code}</li>}
                      {s.category && <li>category: {s.category}</li>}
                      {s.started_at && <li>at: {formatDateTime(s.started_at)}</li>}
                      {lines.map((l) => <li key={l}>{l}</li>)}
                    </ul>
                  </details>
                )}
              </div>
            </li>
          )
        })}
      </ol>

      <p className="text-sm text-muted">{t('conn.result.notTested')}</p>
      <div className="flex items-center gap-2 rounded-md border border-dashed border-border p-3 text-sm text-muted" aria-disabled="true">
        <Lock className="size-4" aria-hidden />
        <span>{t('conn.next.discovery')}</span>
      </div>
    </div>
  )
}
