import { StaleBanner } from '@/components/states'
import { AsOfStamp } from '@/components/ui/AsOfStamp'

/** Per-tab status line: stale banner (when the snapshot is stale), result count and the "as of" stamp. The count is announced once settled. */
export function TabStatus({ asOf, stale, ageSeconds, countText, settled }: {
  asOf: string | undefined
  stale?: boolean
  ageSeconds?: number
  countText: string
  settled: boolean
}) {
  return (
    <>
      {stale && ageSeconds !== undefined && <StaleBanner ageSeconds={ageSeconds} />}
      <p className="sr-only" aria-live="polite" role="status">{settled ? countText : ''}</p>
      <div className="flex min-h-4 flex-wrap items-center justify-between gap-2 text-sm text-muted">
        <span aria-hidden>{countText}</span>
        {asOf && <AsOfStamp iso={asOf} />}
      </div>
    </>
  )
}
