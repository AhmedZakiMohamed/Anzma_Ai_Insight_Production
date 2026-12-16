import type { AlertSeverity } from '@/api/normalize'
import { cn } from '@/lib/utils'
import { severityStyle } from './severityStyle'

/** 3px inline-start edge encoding severity. Place inside a `relative` cell. */
export function SeverityRail({ severity, className }: { severity: AlertSeverity; className?: string }) {
  return <span aria-hidden className={cn('absolute inset-y-0 start-0 w-[3px]', severityStyle[severity].rail, className)} />
}
