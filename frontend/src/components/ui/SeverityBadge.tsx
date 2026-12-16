import type { AlertSeverity } from '@/api/normalize'
import { t } from '@/lib/i18n'
import { cn } from '@/lib/utils'
import { severityStyle } from './severityStyle'

export function SeverityBadge({ severity, className }: { severity: AlertSeverity; className?: string }) {
  const { icon: Icon, badge } = severityStyle[severity]
  return (
    <span
      className={cn('inline-flex h-5 items-center gap-1 rounded-sm border px-1.5 text-xs font-medium', badge, className)}
    >
      <Icon className="size-3" aria-hidden />
      {t(`severity.${severity}`)}
    </span>
  )
}
