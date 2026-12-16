import { CheckCircle2, CircleDot, CircleHelp, Eye, Info, OctagonAlert, TriangleAlert, type LucideIcon } from 'lucide-react'
import type { AlertSeverity, AlertStatus } from '@/api/normalize'

// Static class strings so Tailwind can see them. Colors come from tokens only.
export const severityStyle: Record<AlertSeverity, { icon: LucideIcon; rail: string; badge: string }> = {
  critical: { icon: OctagonAlert, rail: 'bg-critical', badge: 'border-critical bg-critical text-surface' },
  warning: { icon: TriangleAlert, rail: 'bg-warning', badge: 'border-warning bg-warning-bg text-warning' },
  info: { icon: Info, rail: 'bg-info', badge: 'border-transparent bg-info-bg text-info' },
  unknown: { icon: CircleHelp, rail: 'bg-border-strong', badge: 'border-border-strong bg-surface-2 text-muted' },
}

export const statusStyle: Record<AlertStatus, { icon: LucideIcon; pill: string }> = {
  open: { icon: CircleDot, pill: 'border-[1.5px] border-border-strong bg-transparent text-text' },
  acknowledged: { icon: Eye, pill: 'border-transparent bg-surface-2 text-primary' },
  resolved: { icon: CheckCircle2, pill: 'border-transparent bg-ok-bg text-ok' },
  unknown: { icon: CircleHelp, pill: 'border-border-strong bg-surface-2 text-muted' },
}
