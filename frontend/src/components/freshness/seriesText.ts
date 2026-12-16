import type { DataGap } from '@/api/normalize'
import { formatDuration } from '@/lib/format'
import { t } from '@/lib/i18n'

/** Cause as neutral text: UNKNOWN is the only value seen; any other value is shown as received (underscores as spaces), never an error. */
export const causeLabel = (cause: string) => (!cause || cause === 'unknown' ? t('gaps.cause.unknown') : cause.replace(/_/g, ' '))

/** A duration, or N/A when the service sent none. */
export const durationText = (seconds: number | null | undefined) =>
  typeof seconds === 'number' && Number.isFinite(seconds) ? formatDuration(seconds) : t('common.na')

/** Seconds a gap lasted; null while it is still open or when a time cannot be read. */
export const gapDurationSeconds = (g: DataGap) => {
  if (!g.gapEnd) return null
  const s = (Date.parse(g.gapEnd) - Date.parse(g.gapStart)) / 1000
  return Number.isFinite(s) ? s : null
}

export const gapDurationText = (g: DataGap) => (g.gapEnd ? durationText(gapDurationSeconds(g)) : t('gaps.ongoing'))
