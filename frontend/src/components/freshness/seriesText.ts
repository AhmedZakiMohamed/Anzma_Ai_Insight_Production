import type { DataGap } from '@/api/normalize'
import { formatDuration } from '@/lib/format'
import { t } from '@/lib/i18n'

/** Cause as neutral text: UNKNOWN is the only value seen, other values are shown as received. */
export const causeLabel = (cause: string) => (cause === 'unknown' ? t('gaps.cause.unknown') : cause)

/** Seconds a gap lasted; null while it is still open. */
export const gapDurationSeconds = (g: DataGap) => (g.gapEnd ? (Date.parse(g.gapEnd) - Date.parse(g.gapStart)) / 1000 : null)

export const gapDurationText = (g: DataGap) => {
  const s = gapDurationSeconds(g)
  return s === null ? t('gaps.ongoing') : formatDuration(s)
}
