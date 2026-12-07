import type { AlertStatus } from '@/api/normalize'
import { t } from '@/lib/i18n'
import { cn } from '@/lib/utils'
import { statusStyle } from './severityStyle'

export function StatusPill({ status, className }: { status: AlertStatus; className?: string }) {
  const { icon: Icon, pill } = statusStyle[status]
  return (
    <span className={cn('inline-flex h-5 items-center gap-1 rounded-full border px-2 text-xs font-medium', pill, className)}>
      <Icon className="size-3" aria-hidden />
      {t(`status.${status}`)}
    </span>
  )
}
