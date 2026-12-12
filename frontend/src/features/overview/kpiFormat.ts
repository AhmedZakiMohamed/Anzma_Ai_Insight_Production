import type { Kpi, Severity } from '@/api/normalize'
import { formatDecimal } from '@/lib/format'
import { t } from '@/lib/i18n'

/** Lead figures sit in the top row; everything else is secondary. */
export const LEAD_KPIS = ['healthy_assets_pct', 'open_incidents', 'critical_alerts', 'alerts_raised']

const DIGITS: Record<string, number> = { alert_rate_per_hour: 3, avg_packet_loss: 2, avg_zone_temp: 1, healthy_assets_pct: 1, heartbeat_compliance: 1 }

export function formatKpi(k: Kpi): { value: string | null; unit: string } {
  const unit = k.unit === 'C' ? t('unit.celsius') : k.unit === 'alerts/hour' ? t('kpi.unit.perHour') : k.unit
  return { value: k.value === null ? null : formatDecimal(k.value, DIGITS[k.key] ?? 0), unit }
}

export function kpiRail(k: Kpi): Severity | undefined {
  return k.key === 'critical_alerts' && (k.value ?? 0) > 0 ? 'critical' : undefined
}
