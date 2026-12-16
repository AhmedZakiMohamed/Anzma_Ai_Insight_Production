import type { Kpi, Severity } from '@/api/normalize'
import { formatDecimal } from '@/lib/format'
import { t, type MessageKey } from '@/lib/i18n'

/** Lead figures sit in the top row; everything else is secondary. */
export const LEAD_KPIS = ['healthy_assets_pct', 'open_incidents', 'open_critical_alerts', 'critical_alerts', 'alerts_raised']

const DIGITS: Record<string, number> = { alert_rate_per_hour: 3, avg_packet_loss: 2, avg_zone_temp: 1, healthy_assets_pct: 1, heartbeat_compliance: 1 }

export function formatKpi(k: Kpi): { value: string | null; unit: string } {
  const unit = k.unit === 'C' ? t('unit.celsius') : k.unit === 'alerts/hour' ? t('kpi.unit.perHour') : k.unit
  return { value: k.value === null ? null : formatDecimal(k.value, DIGITS[k.key] ?? 0), unit }
}

/** Why a KPI can be N/A: avg_zone_temp is HVAC-only, avg_packet_loss Networking-only; the rest get the generic text. */
export function kpiNaHint(k: Kpi): string {
  const key: MessageKey = k.key === 'avg_zone_temp' ? 'kpi.na.hvacOnly' : k.key === 'avg_packet_loss' ? 'kpi.na.networkOnly' : 'kpi.na.hint'
  return t(key)
}

export function kpiRail(k: Kpi): Severity | undefined {
  return (k.key === 'critical_alerts' || k.key === 'open_critical_alerts') && (k.value ?? 0) > 0 ? 'critical' : undefined
}
