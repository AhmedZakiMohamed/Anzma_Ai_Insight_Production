import { locale, t, tf } from './i18n'

const UNITS: [Intl.RelativeTimeFormatUnit, number][] = [
  ['year', 31_536_000],
  ['month', 2_592_000],
  ['day', 86_400],
  ['hour', 3_600],
  ['minute', 60],
]

export function formatDateTime(iso: string): string {
  return new Intl.DateTimeFormat(locale.lang, { dateStyle: 'medium', timeStyle: 'medium' }).format(new Date(iso))
}

export function formatNumber(n: number): string {
  return new Intl.NumberFormat(locale.lang).format(n)
}

/** Count that may be missing: null is "N/A", never 0. */
export function formatNumberOrNa(n: number | null): string {
  return n === null ? t('common.na') : formatNumber(n)
}

export function formatRelative(iso: string, now = Date.now()): string {
  const rtf = new Intl.RelativeTimeFormat(locale.lang, { numeric: 'auto' })
  const diff = Math.round((new Date(iso).getTime() - now) / 1000)
  const abs = Math.abs(diff)
  for (const [unit, secs] of UNITS) {
    if (abs >= secs) return rtf.format(Math.trunc(diff / secs), unit)
  }
  return rtf.format(Math.trunc(diff / 60), 'minute')
}

/** Number with at most `maxFractionDigits` decimals, locale-aware. */
export function formatDecimal(n: number, maxFractionDigits: number): string {
  return new Intl.NumberFormat(locale.lang, { maximumFractionDigits: maxFractionDigits }).format(n)
}

/** Stamp for "as of" labels: local date, time and zone. */
export function formatAsOf(iso: string): string {
  return new Intl.DateTimeFormat(locale.lang, {
    day: 'numeric',
    month: 'short',
    hour: '2-digit',
    minute: '2-digit',
    timeZoneName: 'short',
  }).format(new Date(iso))
}

/** Hour-of-day tick for chart axes. */
export function formatClock(iso: string): string {
  return new Intl.DateTimeFormat(locale.lang, { hour: '2-digit', minute: '2-digit' }).format(new Date(iso))
}

export function formatHours(n: number): string {
  if (n === 1) return t('hours.one')
  if (n >= 72 && n % 24 === 0) return tf('hours.days', { n: n / 24 })
  return tf('hours.other', { n })
}

/** Compact duration such as "3h 10m": the two largest non-zero units (days, hours, minutes), seconds only below a minute. */
export function formatDuration(totalSeconds: number): string {
  const secs = Math.max(0, Math.round(totalSeconds))
  const unit = (n: number, u: 'day' | 'hour' | 'minute' | 'second') =>
    new Intl.NumberFormat(locale.lang, { style: 'unit', unit: u, unitDisplay: 'narrow' }).format(n)
  const d = Math.floor(secs / 86_400)
  const h = Math.floor((secs % 86_400) / 3_600)
  const m = Math.floor((secs % 3_600) / 60)
  const parts: string[] = []
  if (d) parts.push(unit(d, 'day'))
  if (h) parts.push(unit(h, 'hour'))
  if (m && d === 0) parts.push(unit(m, 'minute'))
  if (parts.length === 0) parts.push(m ? unit(m, 'minute') : unit(secs, 'second'))
  return parts.join(' ')
}
