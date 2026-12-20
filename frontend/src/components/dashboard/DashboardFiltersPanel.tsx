import { Label } from '@/components/ui/label'
import { Button } from '@/components/ui/button'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import type { LayoutFilters } from '@/api/normalize'
import { formatHours } from '@/lib/format'
import { t } from '@/lib/i18n'
import type { Option } from './WidgetSettings'

const NONE = '__none__'

function Pick({ id, label, value, options, onChange }: {
  id: string; label: string; value: string | undefined; options: Option[]; onChange: (v: string | undefined) => void
}) {
  const shown = value && !options.some((o) => o.value === value) ? [...options, { value, label: value }] : options
  return (
    <div className="space-y-1">
      <Label htmlFor={id}>{label}</Label>
      <Select value={value ?? NONE} onValueChange={(v) => onChange(v === NONE ? undefined : v)}>
        <SelectTrigger id={id} size="sm" className="w-44"><SelectValue /></SelectTrigger>
        <SelectContent>
          <SelectItem value={NONE}>{t('builder.filters.any')}</SelectItem>
          {shown.map((o) => <SelectItem key={o.value} value={o.value}>{o.label}</SelectItem>)}
        </SelectContent>
      </Select>
    </div>
  )
}

/** The dashboard's own saved filters (period, building, system): where it starts when opened. Edited in the draft, saved with the layout. */
export function DashboardFiltersPanel({ filters, hoursChoices, buildings, systems, onChange, onUseCurrent }: {
  filters: LayoutFilters
  hoursChoices: number[]
  buildings: Option[]
  systems: Option[]
  onChange: (next: LayoutFilters) => void
  /** Copies the filters now in the address into the draft. */
  onUseCurrent: () => void
}) {
  const has = !!(filters.hours || filters.buildingCode || filters.systemCode)
  const hours = filters.hours && !hoursChoices.includes(filters.hours) ? [...hoursChoices, filters.hours].sort((a, b) => a - b) : hoursChoices
  return (
    <section aria-labelledby="dash-filters-h" className="rounded-lg border border-border bg-surface p-3">
      <h2 id="dash-filters-h" className="text-sm font-semibold">{t('builder.filters.title')}</h2>
      <p className="mt-1 text-xs text-muted">{t('builder.filters.help')}</p>
      <div className="mt-2 flex flex-wrap items-end gap-3">
        <Pick id="df-hours" label={t('filter.hours')} value={filters.hours ? String(filters.hours) : undefined}
          options={hours.map((h) => ({ value: String(h), label: formatHours(h) }))}
          onChange={(v) => onChange({ ...filters, hours: v ? Number(v) : undefined })} />
        <Pick id="df-building" label={t('filter.building')} value={filters.buildingCode} options={buildings}
          onChange={(v) => onChange({ ...filters, buildingCode: v })} />
        <Pick id="df-system" label={t('filter.system')} value={filters.systemCode} options={systems}
          onChange={(v) => onChange({ ...filters, systemCode: v })} />
        <Button type="button" variant="outline" size="sm" onClick={onUseCurrent}>{t('builder.filters.useCurrent')}</Button>
        <Button type="button" variant="ghost" size="sm" disabled={!has} onClick={() => onChange({})}>{t('builder.filters.clear')}</Button>
      </div>
    </section>
  )
}
