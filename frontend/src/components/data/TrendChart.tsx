import { useEffect, useRef, useState } from 'react'
import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { Skeleton } from '@/components/ui/skeleton'
import { formatClock, formatDateTime, formatDecimal } from '@/lib/format'
import { t, tf } from '@/lib/i18n'

export interface TrendSeries {
  key: string
  label: string
  values: (number | null)[]
  /** A chart token, e.g. `var(--chart-1)`. */
  color: string
  /** SVG dash pattern, e.g. `4 3`, to tell two series of one color apart. */
  dash?: string
}

interface Props {
  buckets: string[]
  series: TrendSeries[]
  /** Accessible description of what the chart shows. */
  summary: string
  unit?: string
  /** Where each line carries its direct label: its latest reading or its highest point. */
  labelAt?: 'last' | 'peak'
  /** Reference lines taken from the data (e.g. rule thresholds). Drawn only when given. */
  thresholds?: { value: number; label: string }[]
  height?: number
  maxFractionDigits?: number
}

type LabelProps = { x?: number | string; y?: number | string; index?: number }
interface Box { l: number; r: number; y: number }

const AXIS_WIDTH = 40
const LABEL_HEIGHT = 13
const CHAR_PX = 6.8
const SWATCH_PX = 14
const DEFAULT_WIDTH = 360

function pickIndex(values: (number | null)[], at: 'last' | 'peak') {
  let idx = -1
  values.forEach((v, i) => {
    if (v === null) return
    if (idx === -1 || (at === 'last' ? true : v > (values[idx] as number))) idx = i
  })
  return idx
}

const clamp = (v: number, lo: number, hi: number) => Math.min(Math.max(v, lo), Math.max(lo, hi))

/** Width of an element, kept current as it resizes (0 until first measured). */
function useWidth() {
  const ref = useRef<HTMLDivElement>(null)
  const [width, setWidth] = useState(0)
  useEffect(() => {
    const el = ref.current
    if (!el) return
    const ro = new ResizeObserver(() => setWidth(el.clientWidth))
    ro.observe(el)
    setWidth(el.clientWidth)
    return () => ro.disconnect()
  }, [])
  return { ref, width }
}

/** Blank plot area at the chart's height. */
export function TrendChartSkeleton({ height = 180 }: { height?: number }) {
  return <Skeleton className="w-full" style={{ height }} />
}

/**
 * Thin lines with direct labels instead of a legend, token colors only.
 * Labels are sized to the measured width, kept inside the plot and nudged apart so they never overlap.
 * A visually hidden table carries every value, so the chart is not hover-only.
 */
export function TrendChart({ buckets, series, summary, unit = '', labelAt = 'last', thresholds, height = 180, maxFractionDigits = 1 }: Props) {
  const { ref, width: measured } = useWidth()
  const width = measured || DEFAULT_WIDTH
  const data = buckets.map((b, i) => ({ t: b, ...Object.fromEntries(series.map((s) => [s.key, s.values[i] ?? null])) }))
  const fmt = (v: number) => `${formatDecimal(v, maxFractionDigits)}${unit ? ` ${unit}` : ''}`
  const peakMode = labelAt === 'peak'

  const textOf = (s: TrendSeries) => {
    const at = pickIndex(s.values, labelAt)
    return at === -1 ? '' : `${s.label} ${fmt(s.values[at] as number)}`
  }
  const boxWidth = (text: string) => SWATCH_PX + text.length * CHAR_PX
  const widest = Math.max(0, ...series.map((s) => boxWidth(textOf(s))))
  // "last" labels sit to the right of the plot when there is room; otherwise they move inside the plot, ending at their point.
  const roomRight = Math.max(0, width * 0.4)
  const inside = !peakMode && widest + 12 > roomRight
  const marginRight = peakMode || inside ? 16 : Math.ceil(widest + 12)

  const placed = new Map<number, Box>()
  const place = (si: number, x: number, y: number, text: string): { left: number; base: number } => {
    const w = boxWidth(text)
    const plotRight = width - marginRight
    let left: number
    let base: number
    if (peakMode) {
      left = clamp(x - w / 2, AXIS_WIDTH + 4, plotRight - w)
      base = y - 8 < 10 ? y + 16 : y - 8
    } else if (inside) {
      left = clamp(x - w - 4, AXIS_WIDTH + 4, plotRight - w)
      base = y - 8 < 10 ? y + 16 : y - 8
    } else {
      left = x + 8
      base = y + 4
    }
    const free = (b: number) =>
      b >= 10 && b <= height - 8 &&
      [...placed].every(([j, o]) => j >= si || Math.abs(o.y - b) >= LABEL_HEIGHT || o.r <= left || o.l >= left + w)
    const step = LABEL_HEIGHT
    const offset = [0, step, -step, 2 * step, -2 * step, 3 * step, -3 * step].find((d) => free(base + d)) ?? 0
    base += offset
    placed.set(si, { l: left, r: left + w, y: base })
    return { left, base }
  }

  const latest = (s: TrendSeries) => [...s.values].reverse().find((v) => v !== null)
  const latestText = series.map((s) => `${s.label} ${latest(s) == null ? t('chart.data.none') : fmt(latest(s) as number)}`).join(', ')

  return (
    <div ref={ref} dir="ltr" className="w-full text-xs">
      <div role="img" aria-label={summary} style={{ height }} className="w-full">
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={data} margin={{ top: 16, right: marginRight, bottom: 0, left: 0 }}>
            <CartesianGrid vertical={false} stroke="var(--border)" strokeWidth={1} />
            <XAxis
              dataKey="t"
              tickFormatter={formatClock}
              tick={{ fill: 'var(--text-muted)', fontSize: 12 }}
              tickLine={false}
              axisLine={{ stroke: 'var(--border-strong)' }}
              minTickGap={48}
            />
            <YAxis
              width={AXIS_WIDTH}
              tick={{ fill: 'var(--text-muted)', fontSize: 12 }}
              tickLine={false}
              axisLine={false}
              allowDecimals={maxFractionDigits > 0}
              tickFormatter={(v: number) => formatDecimal(v, maxFractionDigits)}
            />
            {thresholds?.map((th) => (
              <ReferenceLine
                key={th.label}
                y={th.value}
                stroke="var(--border-strong)"
                strokeDasharray="4 3"
                label={{ value: th.label, position: 'insideTopRight', fill: 'var(--text-muted)', fontSize: 12 }}
              />
            ))}
            <Tooltip
              isAnimationActive={false}
              cursor={{ stroke: 'var(--border-strong)' }}
              content={({ active, payload, label }) =>
                active && payload?.length ? (
                  <div className="rounded-sm border border-border bg-surface px-2 py-1.5 text-xs shadow-overlay">
                    <p className="mb-1 text-muted">{formatClock(String(label))}</p>
                    {payload.map((p) => (
                      <p key={String(p.dataKey)} className="flex items-center gap-2">
                        <span aria-hidden className="size-2 rounded-full" style={{ background: p.color }} />
                        <span>{p.name}</span>
                        <span className="ms-auto ps-3 font-medium tabular-nums">
                          {typeof p.value === 'number' ? fmt(p.value) : ''}
                        </span>
                      </p>
                    ))}
                  </div>
                ) : null
              }
            />
            {series.map((s, si) => {
              const at = pickIndex(s.values, labelAt)
              return (
                <Line
                  key={s.key}
                  dataKey={s.key}
                  name={s.label}
                  type="linear"
                  stroke={s.color}
                  strokeWidth={1.5}
                  strokeDasharray={s.dash}
                  // A reading with a gap on both sides (or the only reading) has no line to draw; show it as a dot.
                  dot={({ cx, cy, index }: { cx?: number; cy?: number; index?: number }) => {
                    const i = index ?? -1
                    const lone = s.values[i] != null && s.values[i - 1] == null && s.values[i + 1] == null
                    return lone && cx !== undefined && cy !== undefined
                      ? <circle key={i} cx={cx} cy={cy} r={2.5} fill={s.color} />
                      : <g key={i} />
                  }}
                  activeDot={{ r: 3 }}
                  isAnimationActive={false}
                  connectNulls={false}
                  label={({ x, y, index }: LabelProps) => {
                    if (index !== at) return <g />
                    const text = textOf(s)
                    const { left, base } = place(si, Number(x), Number(y), text)
                    return (
                      <g>
                        <line x1={left} x2={left + SWATCH_PX - 4} y1={base - 4} y2={base - 4} stroke={s.color} strokeWidth={2} strokeDasharray={s.dash} />
                        <text x={left + SWATCH_PX} y={base} textAnchor="start" fill="var(--text)" fontSize={12}>{text}</text>
                      </g>
                    )
                  }}
                />
              )
            })}
          </LineChart>
        </ResponsiveContainer>
      </div>
      <p className="sr-only">{tf('chart.data.latest', { values: latestText })}</p>
      <table className="sr-only">
        <caption>{summary}</caption>
        <thead>
          <tr>
            <th scope="col">{t('chart.data.time')}</th>
            {series.map((s) => <th key={s.key} scope="col">{s.label}</th>)}
          </tr>
        </thead>
        <tbody>
          {buckets.map((b, i) => (
            <tr key={b}>
              <th scope="row">{formatDateTime(b)}</th>
              {series.map((s) => <td key={s.key}>{s.values[i] == null ? t('chart.data.none') : fmt(s.values[i] as number)}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
