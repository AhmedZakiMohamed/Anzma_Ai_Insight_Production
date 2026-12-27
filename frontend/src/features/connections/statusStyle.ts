import { CircleCheck, CircleDashed, OctagonAlert, TriangleAlert, type LucideIcon } from 'lucide-react'
import type { MessageKey } from '@/lib/i18n'
import type { ConnectionStatus } from '@/api/models/bmsConnections'
import type { Tone } from './connectionLogic'

// Static class strings so Tailwind sees them; colours come from tokens only. State is never colour-only: every tone has its own icon and text.
export const toneStyle: Record<Tone, { icon: LucideIcon; pill: string; box: string }> = {
  ok: { icon: CircleCheck, pill: 'border-transparent bg-ok-bg text-ok', box: 'border-ok bg-ok-bg text-ok' },
  warning: { icon: TriangleAlert, pill: 'border-warning bg-warning-bg text-warning', box: 'border-warning bg-warning-bg text-warning' },
  critical: { icon: OctagonAlert, pill: 'border-critical bg-critical-bg text-critical', box: 'border-critical bg-critical-bg text-critical' },
  neutral: { icon: CircleDashed, pill: 'border-transparent bg-offline-bg text-offline', box: 'border-border bg-surface-2 text-muted' },
}

export const statusLabel: Record<ConnectionStatus, MessageKey> = {
  untested: 'conn.status.untested', connected: 'conn.status.connected', connected_with_warnings: 'conn.status.connected_with_warnings',
  connection_failed: 'conn.status.connection_failed', authentication_failed: 'conn.status.authentication_failed',
  configuration_invalid: 'conn.status.configuration_invalid', connection_lost: 'conn.status.connection_lost',
}
