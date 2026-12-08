import type { SystemHealth } from '@/api/normalize'
import { HealthPill } from '@/components/ui/HealthPill'
import { healthStyle } from '@/components/ui/healthStyle'
import { t, tf, type MessageKey } from '@/lib/i18n'
import { cn } from '@/lib/utils'

type AssetState = 'critical' | 'warning' | 'noData' | 'unknown' | 'ok'
const ORDER: AssetState[] = ['critical', 'warning', 'noData', 'unknown', 'ok']
const BLOCK: Record<AssetState, string> = {
  critical: 'bg-critical',
  warning: 'bg-warning',
  ok: 'bg-ok',
  unknown: 'bg-offline',
  noData: 'border border-offline bg-transparent',
}

function summary(s: SystemHealth) {
  const issues = ORDER.filter((k) => k !== 'ok' && s[k] > 0).map((k) => tf(`health.count.${k}` as MessageKey, { n: s[k] }))
  if (issues.length === 0) return tf(s.assets === 1 ? 'overview.health.assets.one' : 'overview.health.assets.other', { n: s.assets })
  return tf(s.assets === 1 ? 'overview.health.issues.one' : 'overview.health.issues.other', { n: s.assets, detail: issues.join(', ') })
}

/** The five systems as one band: the Overview's dominant element. A severity rail and a pill carry each state. */
export function SystemHealthStrip({ systems }: { systems: SystemHealth[] }) {
  return (
    <ul aria-label={t('overview.health.label')} className="grid grid-cols-2 gap-px bg-border md:grid-cols-3 xl:grid-cols-5">
      {systems.map((s) => {
        const st = healthStyle[s.status]
        const blocks = ORDER.flatMap((k) => Array.from({ length: s[k] }, () => k))
        const detail = ORDER.filter((k) => s[k] > 0).map((k) => tf(`health.count.${k}` as MessageKey, { n: s[k] })).join(', ')
        return (
          <li key={s.type} className={cn('relative flex flex-col gap-3 py-4 ps-5 pe-4', st.cell)}>
            <span aria-hidden className={cn('absolute inset-y-0 start-0 w-[3px]', st.rail)} />
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="text-lg font-semibold">{t(`system.${s.type}`)}</h3>
              <HealthPill status={s.status} />
            </div>
            <div role="img" aria-label={tf('overview.health.assetStates', { detail })} className="flex gap-1">
              {blocks.map((k, i) => (
                <span key={i} className={cn('h-2 min-w-0 max-w-8 flex-1 rounded-sm', BLOCK[k])} />
              ))}
            </div>
            <p className="text-sm text-muted">{summary(s)}</p>
          </li>
        )
      })}
    </ul>
  )
}
