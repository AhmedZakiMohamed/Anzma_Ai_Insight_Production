import { Download } from 'lucide-react'
import { toast } from 'sonner'
import type { AnalyticsResult } from '@/api/normalize'
import { Button } from '@/components/ui/button'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { analyticsCsv, analyticsCsvName, downloadBlob } from '@/lib/export'
import { t, tf } from '@/lib/i18n'

/** Client-side CSV. Enabled only for a response that matches the verified shape. */
export function ExportCsvButton({ result }: { result: AnalyticsResult | null | undefined }) {
  const reason = !result ? t('analytics.export.noResult') : !result.verified ? t('analytics.export.unverified') : undefined
  const run = () => {
    if (!result?.verified) return
    try {
      const file = analyticsCsvName(result)
      downloadBlob(analyticsCsv(result), file)
      toast.success(tf('analytics.export.done', { file }))
    } catch (e) {
      toast.error(tf('analytics.export.failed', { message: e instanceof Error ? e.message : String(e) }))
    }
  }
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span tabIndex={reason ? 0 : undefined} className="inline-flex">
          <Button variant="outline" size="sm" disabled={!!reason} aria-disabled={!!reason} onClick={run}>
            <Download aria-hidden />
            {t('analytics.export.csv')}
          </Button>
        </span>
      </TooltipTrigger>
      {reason && <TooltipContent>{reason}</TooltipContent>}
    </Tooltip>
  )
}
