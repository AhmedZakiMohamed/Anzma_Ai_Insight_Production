import type { HealthStatus } from '@/api/normalize'
import { t } from '@/lib/i18n'
import { cn } from '@/lib/utils'
import { healthStyle } from './healthStyle'

export function HealthPill({ status, className }: { status: HealthStatus; className?: string }) {
  const { icon: Icon, pill } = healthStyle[status]
  return (
    <span className={cn('inline-flex h-6 items-center gap-1 rounded-full border px-2 text-sm font-medium', pill, className)}>
      <Icon className="size-3.5" aria-hidden />
      {t(`health.${status}`)}
    </span>
  )
}
