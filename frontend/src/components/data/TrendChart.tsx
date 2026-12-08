import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { formatClock, formatDecimal } from '@/lib/format'

export interface TrendSeries {
  key: string
  label: string
  values: (number | null)[]
  /** A chart token, e.g. `var(--chart-1)`. */
  color: string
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

function pickIndex(values: (number | null)[], at: 'last' | 'peak') {
  let idx = -1
  values.forEach((v, i) => {
    if (v === null) return
    if (idx === -1 || (at === 'last' ? true : v > (values[idx] as number))) idx = i
  })
  return idx
}

/** Thin lines, direct labels instead of a legend, token colors only. */
export function TrendChart({ buckets, series, summary, unit = '', labelAt = 'last', thresholds, height = 180, maxFractionDigits = 1 }: Props) {
  const data = buckets.map((t, i) => ({ t, ...Object.fromEntries(series.map((s) => [s.key, s.values[i] ?? null])) }))
  const fmt = (v: number) => `${formatDecimal(v, maxFractionDigits)}${unit ? ` ${unit}` : ''}`
  const peakMode = labelAt === 'peak'
  return (
    <div role="img" aria-label={summary} dir="ltr" style={{ height }} className="w-full text-xs">
      <ResponsiveContainer width="100%" height="100%">
        <LineChart data={data} margin={{ top: 16, right: peakMode ? 16 : 88, bottom: 0, left: 0 }}>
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
            width={40}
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
          {series.map((s) => {
            const at = pickIndex(s.values, labelAt)
            return (
              <Line
                key={s.key}
                dataKey={s.key}
                name={s.label}
                type="linear"
                stroke={s.color}
                strokeWidth={1.5}
                dot={false}
                activeDot={{ r: 3 }}
                isAnimationActive={false}
                connectNulls={false}
                label={({ x, y, index }: LabelProps) =>
                  index === at ? (
                    <text
                      x={Number(x) + (peakMode ? 0 : 8)}
                      y={Number(y) + (peakMode ? -8 : 4)}
                      textAnchor={peakMode ? 'middle' : 'start'}
                      fill="var(--text)"
                      fontSize={12}
                    >
                      {s.label} {fmt(s.values[at] as number)}
                    </text>
                  ) : (
                    <g />
                  )
                }
              />
            )
          })}
        </LineChart>
      </ResponsiveContainer>
    </div>
  )
}
