import { ChevronLeft, ChevronRight } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { formatNumber } from '@/lib/format'
import { t, tf } from '@/lib/i18n'

interface Props {
  offset: number
  limit: number
  shown: number
  total: number
  pageSizes: readonly number[]
  /** The service's next_offset (null = last page). Omit to derive it from the total. */
  nextOffset?: number | null
  onChange: (next: { offset?: number; limit?: number }) => void
}

export function TablePagination({ offset, limit, shown, total, pageSizes, nextOffset, onChange }: Props) {
  const from = shown === 0 ? 0 : offset + 1
  const to = offset + shown
  const hasNext = nextOffset === undefined ? to < total : nextOffset !== null
  return (
    <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border px-4 py-2 text-sm text-muted">
      <div className="flex items-center gap-2">
        <span id="page-size-label">{t('table.pageSize')}</span>
        <Select value={String(limit)} onValueChange={(v) => onChange({ limit: Number(v), offset: 0 })}>
          <SelectTrigger size="sm" aria-labelledby="page-size-label" className="w-20">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {pageSizes.map((n) => (
              <SelectItem key={n} value={String(n)}>{n}</SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
      <div className="flex items-center gap-2">
        <span className="tabular-nums" dir="ltr">
          {tf('table.range', { from: formatNumber(from), to: formatNumber(to), total: formatNumber(total) })}
        </span>
        <Button
          variant="outline" size="icon" className="size-8" aria-label={t('table.prev')}
          disabled={offset === 0} onClick={() => onChange({ offset: Math.max(0, offset - limit) })}
        >
          <ChevronLeft className="rtl:rotate-180" aria-hidden />
        </Button>
        <Button
          variant="outline" size="icon" className="size-8" aria-label={t('table.next')}
          disabled={!hasNext} onClick={() => onChange({ offset: nextOffset ?? offset + limit })}
        >
          <ChevronRight className="rtl:rotate-180" aria-hidden />
        </Button>
      </div>
    </div>
  )
}
