import { Radio, RefreshCw, ShieldOff, WifiOff, type LucideIcon } from 'lucide-react'
import { useLiveAlerts } from '@/api/hooks/useLiveAlerts'
import type { ConnectionState } from '@/api/socket'
import { t } from '@/lib/i18n'

const STYLE: Record<ConnectionState, { icon: LucideIcon; cls: string; label: Parameters<typeof t>[0] }> = {
  live: { icon: Radio, cls: 'bg-ok-bg text-ok', label: 'connection.live' },
  connecting: { icon: RefreshCw, cls: 'bg-warning-bg text-warning', label: 'connection.connecting' },
  reconnecting: { icon: RefreshCw, cls: 'bg-warning-bg text-warning', label: 'connection.reconnecting' },
  offline: { icon: WifiOff, cls: 'bg-offline-bg text-offline', label: 'connection.offline' },
  unavailable: { icon: WifiOff, cls: 'bg-offline-bg text-offline', label: 'connection.unavailable' },
  forbidden: { icon: ShieldOff, cls: 'bg-offline-bg text-offline', label: 'connection.forbidden' },
}

/** Live-alerts connection state: icon plus text, never color alone. */
export function ConnectionBadge() {
  const { state } = useLiveAlerts()
  const { icon: Icon, cls, label } = STYLE[state]
  return (
    <span
      role="status"
      aria-label={`${t('connection.label')}: ${t(label)}`}
      className={`inline-flex h-7 items-center gap-1.5 rounded-full px-2.5 text-xs font-medium ${cls}`}
    >
      <Icon className="size-3.5" aria-hidden />
      {t(label)}
    </span>
  )
}
