import { CheckCircle2, CircleCheck, CircleDot, Info, OctagonAlert, TriangleAlert, type LucideIcon } from 'lucide-react'
import type { AlertStatus, Severity } from '@/api/normalize'

// Static class strings so Tailwind can see them. Colors come from tokens only.
export const severityStyle: Record<Severity, { icon: LucideIcon; rail: string; badge: string }> = {
  critical: { icon: OctagonAlert, rail: 'bg-critical', badge: 'border-critical bg-critical text-surface' },
  warning: { icon: TriangleAlert, rail: 'bg-warning', badge: 'border-warning bg-warning-bg text-warning' },
  info: { icon: Info, rail: 'bg-info', badge: 'border-transparent bg-info-bg text-info' },
}

export const statusStyle: Record<AlertStatus, { icon: LucideIcon; pill: string }> = {
  open: { icon: CircleDot, pill: 'border-[1.5px] border-border-strong bg-transparent text-text' },
  acknowledged: { icon: CircleCheck, pill: 'border-transparent bg-surface-2 text-primary' },
  resolved: { icon: CheckCircle2, pill: 'border-transparent bg-ok-bg text-ok' },
}
