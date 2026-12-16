import type { HealthStatus } from '@/api/normalize'
import { t } from '@/lib/i18n'
import { cn } from '@/lib/utils'
import { healthStyle } from './healthStyle'

/** `label` replaces the default text (used to show an unrecognised server status as plain text on the neutral pill). */
export function HealthPill({ status, label, className }: { status: HealthStatus; label?: string; className?: string }) {
  const { icon: Icon, pill } = healthStyle[status]
  return (
    <span className={cn('inline-flex h-6 items-center gap-1 rounded-full border px-2 text-sm font-medium', pill, className)}>
      <Icon className="size-3.5" aria-hidden />
      {label || t(`health.${status}`)}
    </span>
  )
}
