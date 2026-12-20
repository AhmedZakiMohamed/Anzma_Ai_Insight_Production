import { useLocation, useNavigate } from 'react-router'
import { isOwned, type DashboardList } from '@/api/normalize'
import { t, tf } from '@/lib/i18n'
import { dashboardPath } from './dashboardPath'

/** Switch between your dashboards and the ones shared with you. Each keeps its own layout and its own saved filters, so the filters in the address and customize mode do not carry over. */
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
        {(() => {
          const mine = list.dashboards.filter(isOwned)
          const shared = list.dashboards.filter((d) => !isOwned(d))
          const label = (d: (typeof mine)[number]) => ((isOwned(d) ? d.name : tf('dashboards.option.shared', { name: d.name, owner: d.ownerName ?? '' })) + (d.isDefault ? ` ${t('dashboards.option.defaultSuffix')}` : ''))
          const opts = (rows: typeof mine) => rows.map((d) => <option key={d.id} value={d.id}>{label(d)}</option>)
          return shared.length === 0 ? opts(mine) : <>
            {mine.length > 0 && <optgroup label={t('dashboards.optgroup.mine')}>{opts(mine)}</optgroup>}
            <optgroup label={t('dashboards.optgroup.shared')}>{opts(shared)}</optgroup>
          </>
        })()}
      </select>
    </label>
  )
}
