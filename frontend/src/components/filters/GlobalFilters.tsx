import { useMatch } from 'react-router'
import { useDashboardFilters } from '@/api/hooks/useDashboard'
import { SYSTEM_TYPES } from '@/api/normalize'
import { formatHours } from '@/lib/format'
import { t } from '@/lib/i18n'
import { FilterBar } from './FilterBar'
import { FilterSelect } from './FilterSelect'
import { HOURS_OPTIONS, useDashboardParams } from './useDashboardParams'

/** System, building and period for dashboard screens, URL-synced. Rendered in the top bar. */
export function GlobalFilters() {
  const onOverview = useMatch({ path: '/', end: true })
  const { filters, update, clear, count } = useDashboardParams()
  const options = useDashboardFilters()
  if (!onOverview) return null

  const systems = (options.data?.systems.map((s) => s.code) ?? SYSTEM_TYPES).map((code) => ({
    value: code,
    label: t(`system.${code}`),
  }))
  const buildings = (options.data?.buildings ?? []).map((b) => ({ value: b.code, label: b.name }))
  const hours = HOURS_OPTIONS.includes(filters.hours) ? HOURS_OPTIONS : [...HOURS_OPTIONS, filters.hours].sort((a, b) => a - b)

  return (
    <FilterBar active={count > 0} count={count} onClear={clear}>
      <FilterSelect
        label={t('filter.system')}
        value={filters.systemType}
        options={systems}
        onChange={(systemType) => update({ systemType })}
      />
      <FilterSelect
        label={t('filter.building')}
        value={filters.building}
        options={buildings}
        onChange={(building) => update({ building })}
      />
      <FilterSelect
        allowAny={false}
        label={t('filter.hours')}
        value={String(filters.hours)}
        options={hours.map((h) => ({ value: String(h), label: formatHours(h) }))}
        onChange={(h) => h && update({ hours: Number(h) })}
      />
    </FilterBar>
  )
}
