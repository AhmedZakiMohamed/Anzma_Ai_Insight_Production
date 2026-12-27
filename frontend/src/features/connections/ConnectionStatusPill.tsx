import type { ConnectionStatus } from '@/api/models/bmsConnections'
import { t } from '@/lib/i18n'
import { cn } from '@/lib/utils'
import { STATUS_TONE } from './connectionLogic'
import { statusLabel, toneStyle } from './statusStyle'

export function ConnectionStatusPill({ status, className }: { status: ConnectionStatus; className?: string }) {
  const { icon: Icon, pill } = toneStyle[STATUS_TONE[status] ?? 'neutral']
  return (
    <span className={cn('inline-flex h-5 items-center gap-1 rounded-full border px-2 text-xs font-medium', pill, className)}>
      <Icon className="size-3" aria-hidden />
      {t(statusLabel[status] ?? 'conn.status.untested')}
    </span>
  )
}
