import { Clock } from 'lucide-react'
import { formatDuration } from '@/lib/format'
import { t, tf } from '@/lib/i18n'

/** Page-level notice when the backend says its snapshot is stale (`snapshot_stale: true`). */
export function StaleBanner({ ageSeconds }: { ageSeconds?: number | null }) {
  return (
    <div role="status" className="flex items-start gap-2 rounded-lg border border-stale bg-stale-bg px-3 py-2 text-sm">
      <Clock className="mt-0.5 size-4 shrink-0 text-stale" aria-hidden />
      <p>{typeof ageSeconds === 'number' && Number.isFinite(ageSeconds) ? tf('freshness.stale.banner', { age: formatDuration(ageSeconds) }) : t('freshness.stale.banner.noAge')}</p>
    </div>
  )
}
