import { useContext } from 'react'
import type { SystemHealth } from '@/api/normalize'
import { HealthPill } from '@/components/ui/HealthPill'
import { healthStyle } from '@/components/ui/healthStyle'
import { t, tf, type MessageKey } from '@/lib/i18n'
import { Skeleton } from '@/components/ui/skeleton'
import { cn } from '@/lib/utils'
import { EmbeddedPanelContext } from './panelContext'

type AssetState = 'critical' | 'warning' | 'noData' | 'unknown' | 'ok'
const ORDER: AssetState[] = ['critical', 'warning', 'noData', 'unknown', 'ok']
const BLOCK: Record<AssetState, string> = {
  critical: 'bg-critical',
  warning: 'bg-warning',
  ok: 'bg-ok',
  unknown: 'bg-offline',
  noData: 'border border-offline bg-transparent',
}

// Cells wrap by the width of their container (not the viewport) and share the last row, so no system is squeezed
// and no empty cell shows the divider color. Each cell stays at least 11rem wide.
const STRIP = 'flex flex-wrap gap-px bg-border'
const CELL = 'min-w-44 flex-1 basis-44'
/** Above this many assets, per-asset blocks would shrink to slivers; draw one proportional segment per state instead. */
const MAX_BLOCKS = 24

/** Five blank system cells in the same grid as the strip. */
export function SystemHealthStripSkeleton() {
  return (
    <div className={STRIP}>
      {Array.from({ length: 5 }, (_, i) => (
        <div key={i} className={cn(CELL, 'flex flex-col gap-3 bg-surface py-4 ps-5 pe-4')}>
          <div className="flex items-center justify-between gap-2">
            <Skeleton className="h-6 w-20" />
            <Skeleton className="h-6 w-16 rounded-full" />
          </div>
          <Skeleton className="h-2 w-full" />
          <Skeleton className="h-4 w-32" />
        </div>
      ))}
    </div>
  )
}

function summary(s: SystemHealth) {
  const issues = ORDER.filter((k) => k !== 'ok' && s[k] > 0).map((k) => tf(`health.count.${k}` as MessageKey, { n: s[k] }))
  if (issues.length === 0) return tf(s.assets === 1 ? 'overview.health.assets.one' : 'overview.health.assets.other', { n: s.assets })
  return tf(s.assets === 1 ? 'overview.health.issues.one' : 'overview.health.issues.other', { n: s.assets, detail: issues.join(', ') })
}

/** The five systems as one band: the Overview's dominant element. A severity rail and a pill carry each state. */
export function SystemHealthStrip({ systems }: { systems: SystemHealth[] }) {
  const embedded = useContext(EmbeddedPanelContext)
  const Name = embedded ? 'h4' : 'h3'
  return (
    <ul aria-label={t('overview.health.label')} className={STRIP}>
      {systems.map((s) => {
        const st = healthStyle[s.status]
        const blocks = s.assets <= MAX_BLOCKS ? ORDER.flatMap((k) => Array.from({ length: s[k] }, () => k)) : null
        const detail = ORDER.filter((k) => s[k] > 0).map((k) => tf(`health.count.${k}` as MessageKey, { n: s[k] })).join(', ')
        return (
          <li key={s.type} className={cn(CELL, 'relative flex flex-col gap-3 py-4 ps-5 pe-4', st.cell)}>
            <span aria-hidden className={cn('absolute inset-y-0 start-0 w-[3px]', st.rail)} />
            <div className="flex flex-wrap items-center justify-between gap-2">
              <Name className="text-xl font-semibold">{t(`system.${s.type}`)}</Name>
              <HealthPill status={s.status} />
            </div>
            <div role="img" aria-label={tf('overview.health.assetStates', { detail })} className="flex gap-1">
              {blocks
                ? blocks.map((k, i) => <span key={i} className={cn('h-2 min-w-0 max-w-8 flex-1 rounded-sm', BLOCK[k])} />)
                : ORDER.filter((k) => s[k] > 0).map((k) => (
                    <span key={k} style={{ flexGrow: s[k] }} className={cn('h-2 min-w-2 basis-0 rounded-sm', BLOCK[k])} />
                  ))}
            </div>
            <p className="text-sm text-muted">{summary(s)}</p>
          </li>
        )
      })}
    </ul>
  )
}
