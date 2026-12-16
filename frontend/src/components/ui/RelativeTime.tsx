import { formatDateTime, formatRelative } from '@/lib/format'
import { t } from '@/lib/i18n'
import { Tooltip, TooltipContent, TooltipTrigger } from './tooltip'

/** Relative text; the full timestamp is in the tooltip. Timestamps stay LTR. A missing or unreadable value shows N/A. */
export function RelativeTime({ iso }: { iso: string | null | undefined }) {
  if (!iso || Number.isNaN(new Date(iso).getTime())) return <span className="text-muted">{t('common.na')}</span>
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <time dateTime={iso} dir="ltr" className="cursor-default whitespace-nowrap">
          {formatRelative(iso)}
        </time>
      </TooltipTrigger>
      <TooltipContent dir="ltr">{formatDateTime(iso)}</TooltipContent>
    </Tooltip>
  )
}
