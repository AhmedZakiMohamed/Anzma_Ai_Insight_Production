import { Activity, Gauge } from 'lucide-react'
import type { DetectionMethod } from '@/api/normalize'
import { t } from '@/lib/i18n'

export function DetectionLabel({ method }: { method: DetectionMethod }) {
  const Icon = method === 'anomaly' ? Activity : Gauge
  return (
    <span className="inline-flex items-center gap-1.5">
      <Icon className="size-3.5 text-muted" aria-hidden />
      {t(`detection.${method}`)}
    </span>
  )
}
