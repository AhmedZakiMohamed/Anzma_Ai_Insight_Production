import { useLocation, useNavigate } from 'react-router'
import type { DashboardList } from '@/api/normalize'
import { t, tf } from '@/lib/i18n'
import { dashboardPath } from './dashboardPath'

/** Switch between your dashboards. Each keeps its own layout and its own saved filters, so the filters in the address and customize mode do not carry over. */
export function DashboardSwitcher({ list, currentId }: { list: DashboardList; currentId: number | null }) {
  const navigate = useNavigate()
  const { search } = useLocation()
  if (list.dashboards.length < 2) return null
  const go = (id: number) => {
    const params = new URLSearchParams(search)
    for (const k of ['customize', 'hours', 'system', 'building']) params.delete(k)
    const q = params.toString()
    navigate(`${dashboardPath(id, list.defaultId)}${q ? `?${q}` : ''}`)
  }
  return (
    <label className="inline-flex items-center gap-1.5 text-xs text-muted">
      <span className="sr-only">{t('dashboards.switch')}</span>
      <select value={currentId ?? ''} onChange={(e) => go(Number(e.target.value))} aria-label={t('dashboards.switch')}
        className="h-7 max-w-56 rounded-md border border-border-strong bg-background px-1.5 text-sm text-foreground">
        {list.dashboards.map((d) => <option key={d.id} value={d.id}>{d.isDefault ? tf('dashboards.option.default', { name: d.name }) : d.name}</option>)}
      </select>
    </label>
  )
}
