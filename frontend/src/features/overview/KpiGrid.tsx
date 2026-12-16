import type { Kpi } from '@/api/normalize'
import { KpiCard } from '@/components/data/KpiCard'
import { Skeleton } from '@/components/ui/skeleton'
import { formatKpi, kpiNaHint, kpiRail, LEAD_KPIS } from './kpiFormat'

function Card({ kpi, size }: { kpi: Kpi; size: 'lead' | 'compact' }) {
  const { value, unit } = formatKpi(kpi)
  return <KpiCard label={kpi.label} value={value} unit={unit} sub={kpi.sub} definition={kpi.definition} size={size} rail={kpiRail(kpi)} naHint={kpiNaHint(kpi)} />
}

// One grid for every card: identical column widths, last row left-aligned. Columns follow the container width, not the viewport.
const GRID = 'grid grid-cols-[repeat(auto-fill,minmax(11rem,1fr))] gap-3'

/** Same grid as KpiGrid, one blank card per KPI. */
export function KpiGridSkeleton() {
  return (
    <div className="@container">
      <div className={GRID}>
        {Array.from({ length: LEAD_KPIS.length + 5 }, (_, i) => (
          <div key={i} className="rounded-lg border border-border bg-surface py-3 ps-4 pe-3">
            <Skeleton className="h-4 w-24" />
            <Skeleton className={i < LEAD_KPIS.length ? 'mt-2 h-8 w-16' : 'mt-2 h-6 w-12'} />
          </div>
        ))}
      </div>
    </div>
  )
}

export function KpiGrid({ kpis }: { kpis: Kpi[] }) {
  const lead = LEAD_KPIS.flatMap((key) => kpis.filter((k) => k.key === key))
  const rest = kpis.filter((k) => !LEAD_KPIS.includes(k.key))
  return (
    <div className={GRID}>
      {lead.map((k) => <Card key={k.key} kpi={k} size="lead" />)}
      {rest.map((k) => <Card key={k.key} kpi={k} size="compact" />)}
    </div>
  )
}
