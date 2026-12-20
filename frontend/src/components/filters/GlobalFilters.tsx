import { useMatch, useSearchParams } from 'react-router'
import { useDashboardFilters } from '@/api/hooks/useDashboard'
import { SYSTEM_TYPES } from '@/api/normalize'
import { formatHours } from '@/lib/format'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { t } from '@/lib/i18n'
import { FilterBar } from './FilterBar'
import { FilterSelect } from './FilterSelect'
import { DEFAULT_HOURS, HOURS_OPTIONS, useDashboardParams } from './useDashboardParams'

/** System, building and period for dashboard screens (Overview, Equipment), URL-synced. Rendered in the top bar. */
export function GlobalFilters() {
  // The Overview home and every dashboard of the user share one filter bar (a dashboard's saved filters start in it).
  const onHome = useMatch({ path: '/', end: true })
  const onDashboard = useMatch({ path: '/dashboards/:id', end: true })
  const onOverview = !!onHome || !!onDashboard
  const onEquipment = useMatch({ path: '/equipment', end: true })
  const onIncidents = useMatch({ path: '/incidents', end: true })
  const onFreshness = useMatch({ path: '/freshness', end: true })
  const onAnalytics = useMatch({ path: '/analytics', end: true })
  const onChat = useMatch({ path: '/chat', end: true })
  const onLiveness = useSearchParams()[0].get('tab') === 'liveness'
  const { filters, update, count: rawCount } = useDashboardParams()
  const options = useDashboardFilters()
  if (!onOverview && !onEquipment && !onIncidents && !onFreshness && !onChat && !onAnalytics) return null
  // The incidents and freshness endpoints have no hours window: the control stays visible but disabled, and is not counted or cleared.
  const hoursApply = !onIncidents && !onFreshness && !onAnalytics
  // POST /chat takes building and hours but no system: that control stays visible, disabled, and is not counted or cleared.
  // GET /sources/liveness has no system_type parameter either (Freshness > Source liveness tab).
  const livenessTab = !!onFreshness && onLiveness
  const systemApplies = !onChat && !onAnalytics && !livenessTab
  const count = rawCount - (!hoursApply && filters.hours !== DEFAULT_HOURS ? 1 : 0) - (!systemApplies && filters.systemType ? 1 : 0)
  const onClear = () =>
    update({ building: undefined, ...(hoursApply ? { hours: DEFAULT_HOURS } : {}), ...(systemApplies ? { systemType: undefined } : {}) })

  const systems = (options.data?.systems.map((s) => s.code) ?? SYSTEM_TYPES).map((code) => ({
    value: code,
    label: t(`system.${code}`),
  }))
  const buildings = (options.data?.buildings ?? []).map((b) => ({ value: b.code, label: b.name }))
  const hours = HOURS_OPTIONS.includes(filters.hours) ? HOURS_OPTIONS : [...HOURS_OPTIONS, filters.hours].sort((a, b) => a - b)

  const hoursSelect = (
    <FilterSelect
      allowAny={false}
      disabled={!hoursApply}
      label={t('filter.hours')}
      value={String(filters.hours)}
      options={hours.map((h) => ({ value: String(h), label: formatHours(h) }))}
      onChange={(h) => h && update({ hours: Number(h) })}
    />
  )

  const systemSelect = (
    <FilterSelect
      disabled={!systemApplies}
      label={t('filter.system')}
      value={systemApplies ? filters.systemType : undefined}
      options={systems}
      onChange={(systemType) => update({ systemType })}
    />
  )

  return (
    <FilterBar active={count > 0} count={count} onClear={onClear}>
      {systemApplies ? systemSelect : (
        <Tooltip>
          <TooltipTrigger asChild><span tabIndex={0} className="rounded-md focus-visible:outline-offset-2">{systemSelect}</span></TooltipTrigger>
          <TooltipContent>{t(livenessTab ? 'filter.system.liveness.na' : onAnalytics ? 'filter.system.reports.na' : 'filter.system.na')}</TooltipContent>
        </Tooltip>
      )}
      <FilterSelect
        label={t('filter.building')}
        value={filters.building}
        options={buildings}
        onChange={(building) => update({ building })}
      />
      {hoursApply ? hoursSelect : (
        <Tooltip>
          <TooltipTrigger asChild><span tabIndex={0} className="rounded-md focus-visible:outline-offset-2">{hoursSelect}</span></TooltipTrigger>
          <TooltipContent>{t(onAnalytics ? 'filter.hours.reports.na' : 'filter.hours.na')}</TooltipContent>
        </Tooltip>
      )}
    </FilterBar>
  )
}
