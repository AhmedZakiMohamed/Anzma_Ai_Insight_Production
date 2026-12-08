import type { Kpi } from '@/api/normalize'
import { KpiCard } from '@/components/data/KpiCard'
import { formatKpi, kpiRail, LEAD_KPIS } from './kpiFormat'

function Card({ kpi, size }: { kpi: Kpi; size: 'lead' | 'compact' }) {
  const { value, unit } = formatKpi(kpi)
  return <KpiCard label={kpi.label} value={value} unit={unit} sub={kpi.sub} definition={kpi.definition} size={size} rail={kpiRail(kpi)} />
}

export function KpiGrid({ kpis }: { kpis: Kpi[] }) {
  const lead = LEAD_KPIS.flatMap((key) => kpis.filter((k) => k.key === key))
  const rest = kpis.filter((k) => !LEAD_KPIS.includes(k.key))
  return (
    <div className="space-y-3">
      <div className="grid grid-cols-2 gap-3 xl:grid-cols-4">
        {lead.map((k) => <Card key={k.key} kpi={k} size="lead" />)}
      </div>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-5">
        {rest.map((k) => <Card key={k.key} kpi={k} size="compact" />)}
      </div>
    </div>
  )
}
