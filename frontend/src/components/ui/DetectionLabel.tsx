import { Activity, Gauge } from 'lucide-react'
import type { DetectionMethod } from '@/api/normalize'
import { t } from '@/lib/i18n'

/** `icon={false}` gives the plain text label (dense table rows). */
export function DetectionLabel({ method, icon = true }: { method: DetectionMethod; icon?: boolean }) {
  const Icon = method === 'anomaly' ? Activity : Gauge
  return (
    <span className="inline-flex items-center gap-1.5">
      {icon && <Icon className="size-3.5 text-muted" aria-hidden />}
      {t(`detection.${method}`)}
    </span>
  )
}
