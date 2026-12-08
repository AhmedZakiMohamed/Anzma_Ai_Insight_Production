import { CircleCheck, CircleHelp, OctagonAlert, TriangleAlert, type LucideIcon } from 'lucide-react'
import type { HealthStatus } from '@/api/normalize'

// Static class strings so Tailwind can see them. Colors come from tokens only.
export const healthStyle: Record<HealthStatus, { icon: LucideIcon; rail: string; cell: string; pill: string }> = {
  critical: { icon: OctagonAlert, rail: 'bg-critical', cell: 'bg-critical-bg', pill: 'border-critical bg-critical text-surface' },
  warning: { icon: TriangleAlert, rail: 'bg-warning', cell: 'bg-surface', pill: 'border-warning bg-warning-bg text-warning' },
  ok: { icon: CircleCheck, rail: 'bg-ok', cell: 'bg-surface', pill: 'border-transparent bg-ok-bg text-ok' },
  unknown: { icon: CircleHelp, rail: 'bg-offline', cell: 'bg-surface', pill: 'border-transparent bg-offline-bg text-offline' },
}
