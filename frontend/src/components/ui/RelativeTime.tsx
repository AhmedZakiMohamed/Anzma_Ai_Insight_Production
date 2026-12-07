import { formatDateTime, formatRelative } from '@/lib/format'
import { Tooltip, TooltipContent, TooltipTrigger } from './tooltip'

/** Relative text; the full timestamp is in the tooltip. Timestamps stay LTR. */
export function RelativeTime({ iso }: { iso: string }) {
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
