import { Settings2 } from 'lucide-react'
import { HOURS_CHOICES, hasOverrides, type WidgetConfig } from '@/api/normalize'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { formatHours } from '@/lib/format'
import { t, tf } from '@/lib/i18n'
import { buildingChoices, chooseScope, systemChoices, type ScopeKey, type ScopePair } from './scopeRule'
import { ToolButton } from './WidgetToolbar'

const INHERIT = '__inherit__'

export interface Option { value: string; label: string }
export interface ConfigSupport { hours: boolean; building: boolean; system: boolean }

function Field({ id, label, value, options, inheritAllowed = true, note, onChange }: {
  id: string
  label: string
  value: string | undefined
  options: Option[]
  /** "Dashboard filter" (none) is a valid choice. */
  inheritAllowed?: boolean
  /** Shown instead of the control's choices when nothing can be chosen. */
  note?: string
  onChange: (v: string | undefined) => void
}) {
  const shown = value && !options.some((o) => o.value === value) ? [...options, { value, label: value }] : options
  const disabled = options.length === 0
  return (
    <div className="space-y-1">
      <Label htmlFor={id}>{label}</Label>
      <Select disabled={disabled} value={value ?? INHERIT} onValueChange={(v) => onChange(v === INHERIT ? undefined : v)}>
        <SelectTrigger id={id} size="sm" className="w-full" aria-describedby={disabled ? `${id}-note` : undefined}>
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value={INHERIT} disabled={!inheritAllowed}>{t('builder.settings.inherit')}</SelectItem>
          {shown.map((o) => <SelectItem key={o.value} value={o.value}>{o.label}</SelectItem>)}
        </SelectContent>
      </Select>
      {disabled && note && <p id={`${id}-note`} className="text-xs text-muted">{note}</p>}
    </div>
  )
}

/**
 * Settings for one widget. Offers only the keys the widget supports and only the buildings and systems the catalogue allows.
 * Keys the widget cannot use are never touched, so values stored by the server are sent back unchanged.
 */
export function WidgetSettings({ widgetId, title, defaultTitle, config, support, scopes, buildings, systems, onChange }: {
  /** The placement's instance id (unique on the dashboard): only used to make the field ids unique. */
  widgetId: string
  title: string
  /** Shown in the title field while the placement has no title of its own. */
  defaultTitle: string
  config: WidgetConfig
  support: ConfigSupport
  /** Catalogue scope pairs for this widget; undefined while the catalogue loads (everything is offered, the server decides). */
  scopes: ScopePair[] | undefined
  /** Every building and system that exists; narrowed here by the scope rule. */
  buildings: Option[]
  systems: Option[]
  /** `reset` names the key that was cleared because the new choice made it invalid. */
  onChange: (next: WidgetConfig, reset?: ScopeKey) => void
}) {
  const pairs = scopes ?? [{ buildingCode: null, systemCode: null }]
  const bChoices = buildingChoices(pairs, buildings, config.systemCode)
  const sOptions = systemChoices(pairs, systems, config.buildingCode)
  const pick = (key: ScopeKey, v: string | undefined) => { const r = chooseScope(pairs, config, key, v); onChange(r.config, r.reset) }
  const hours = HOURS_CHOICES.includes(config.hours ?? 0) || config.hours === undefined ? HOURS_CHOICES : [...HOURS_CHOICES, config.hours].sort((a, b) => a - b)
  const own = hasOverrides({
    hours: support.hours ? config.hours : undefined,
    buildingCode: support.building ? config.buildingCode : undefined,
    systemCode: support.system ? config.systemCode : undefined,
  })
  const reset = () => onChange({
    ...config,
    ...(support.hours ? { hours: undefined } : {}),
    ...(support.building ? { buildingCode: undefined } : {}),
    ...(support.system ? { systemCode: undefined } : {}),
  })
  const id = (k: string) => `ws-${widgetId}-${k}`
  return (
    <Popover>
      <PopoverTrigger asChild>
        <ToolButton action="settings" label={tf('builder.tool.settings', { title })}><Settings2 aria-hidden /></ToolButton>
      </PopoverTrigger>
      <PopoverContent aria-label={tf('builder.settings.title', { title })}>
        <p className="mb-1 text-sm font-semibold">{tf('builder.settings.title', { title })}</p>
        <p className="mb-3 text-xs text-muted">{t('builder.settings.help')}</p>
        <div className="space-y-3">
          <div className="space-y-1">
            <Label htmlFor={id('title')}>{t('builder.settings.titleLabel')}</Label>
            <Input id={id('title')} value={config.title ?? ''} maxLength={80} placeholder={defaultTitle} className="h-8"
              onChange={(e) => onChange({ ...config, title: e.target.value.trim() ? e.target.value : undefined })} />
          </div>
          {support.hours && (
            <Field id={id('hours')} label={t('filter.hours')} value={config.hours === undefined ? undefined : String(config.hours)}
              options={hours.map((h) => ({ value: String(h), label: formatHours(h) }))}
              onChange={(v) => onChange({ ...config, hours: v === undefined ? undefined : Number(v) })} />
          )}
          {support.building && (
            <Field id={id('building')} label={t('filter.building')} value={config.buildingCode} options={bChoices.options}
              inheritAllowed={bChoices.anyAllowed} note={t('builder.settings.noBuildings')} onChange={(v) => pick('buildingCode', v)} />
          )}
          {support.system && (
            <Field id={id('system')} label={t('filter.system')} value={config.systemCode} options={sOptions}
              note={t('builder.settings.noSystems')} onChange={(v) => pick('systemCode', v)} />
          )}
          <Button type="button" variant="outline" size="sm" disabled={!own} onClick={reset}>{t('builder.settings.reset')}</Button>
        </div>
      </PopoverContent>
    </Popover>
  )
}
