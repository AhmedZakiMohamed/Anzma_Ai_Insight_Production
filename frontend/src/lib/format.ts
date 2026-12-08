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
