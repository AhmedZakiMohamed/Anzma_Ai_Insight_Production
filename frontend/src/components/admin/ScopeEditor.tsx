import { Globe, Plus, ShieldOff, Trash2 } from 'lucide-react'
import { useMemo } from 'react'
import type { Scope, ScopeOptions } from '@/api/normalize'
import { Button } from '@/components/ui/button'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { t, tf } from '@/lib/i18n'
import { buildingLabel, scopeKind, systemLabel } from './scopeText'

const ALL = '__all__'

function State({ scopes }: { scopes: Scope[] }) {
  const kind = scopeKind(scopes)
  if (kind === 'none')
    return (
      <div role="status" className="flex items-start gap-2 rounded-md border border-warning bg-warning-bg p-3 text-sm text-warning">
        <ShieldOff className="mt-0.5 size-4 shrink-0" aria-hidden />
        <div>
          <p className="font-medium">{t('scope.none')}</p>
          <p>{t('scope.none.warn')}</p>
        </div>
      </div>
    )
  return (
    <div role="status" className="flex items-start gap-2 rounded-md border border-border bg-surface-2 p-3 text-sm">
      <Globe className="mt-0.5 size-4 shrink-0 text-muted" aria-hidden />
      <div>
        <p className="font-medium">{kind === 'all' ? t('scope.all') : tf(scopes.length === 1 ? 'scope.limited.one' : 'scope.limited.other', { n: scopes.length })}</p>
        {kind === 'all' && scopes.length > 1 && <p className="text-muted">{t('scope.redundant')}</p>}
      </div>
    </div>
  )
}

/**
 * Edits a list of (building, system) pairs. Three different states are shown: no rows = NO data access (warning),
 * a row with All/All = everything, anything else = specific. A new row starts on a concrete pair, never on All/All.
 * System codes are DB codes, labelled through normalize.ts.
 */
export function ScopeEditor({ scopes, onChange, options, optionsError, disabled }: {
  scopes: Scope[]
  onChange: (next: Scope[]) => void
  options: ScopeOptions | undefined
  optionsError?: boolean
  disabled?: boolean
}) {
  const names = useMemo(() => new Map(options?.buildings.map((b) => [b.code, b.name])), [options])
  const buildings = useMemo(() => {
    const codes = options?.buildings.map((b) => b.code) ?? []
    return [...new Set([...codes, ...scopes.flatMap((s) => (s.building ? [s.building] : []))])]
  }, [options, scopes])
  const systems = useMemo(() => [...new Set([...(options?.systemCodes ?? []), ...scopes.flatMap((s) => (s.system ? [s.system] : []))])], [options, scopes])
  const set = (i: number, patch: Partial<Scope>) => onChange(scopes.map((s, k) => (k === i ? { ...s, ...patch } : s)))
  const canAdd = !disabled && buildings.length > 0 && systems.length > 0
  const isAll = scopeKind(scopes) === 'all'

  return (
    <div className="space-y-3">
      <State scopes={scopes} />
      <p className="text-xs text-muted">{t('scope.editor.hint')}</p>
      {optionsError && <p role="alert" className="text-sm text-critical">{t('scope.options.error')}</p>}
      {scopes.length > 0 && (
        <ul className="space-y-2">
          {scopes.map((s, i) => (
            <li key={i} className="flex flex-wrap items-center gap-2">
              <Select disabled={disabled} value={s.building ?? ALL} onValueChange={(v) => set(i, { building: v === ALL ? null : v })}>
                <SelectTrigger size="sm" aria-label={`${t('scope.building')}, ${tf('scope.row', { n: i + 1 })}`} className="min-w-44">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value={ALL}>{t('scope.allBuildings')}</SelectItem>
                  {buildings.map((b) => <SelectItem key={b} value={b}>{buildingLabel(b, names)}</SelectItem>)}
                </SelectContent>
              </Select>
              <Select disabled={disabled} value={s.system ?? ALL} onValueChange={(v) => set(i, { system: v === ALL ? null : v })}>
                <SelectTrigger size="sm" aria-label={`${t('scope.system')}, ${tf('scope.row', { n: i + 1 })}`} className="min-w-40">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value={ALL}>{t('scope.allSystems')}</SelectItem>
                  {systems.map((c) => <SelectItem key={c} value={c}>{systemLabel(c)}</SelectItem>)}
                </SelectContent>
              </Select>
              <Button
                type="button" variant="ghost" size="icon-sm" disabled={disabled}
                aria-label={`${t('scope.remove')}, ${tf('scope.row', { n: i + 1 })}`}
                onClick={() => onChange(scopes.filter((_, k) => k !== i))}
              >
                <Trash2 aria-hidden />
              </Button>
            </li>
          ))}
        </ul>
      )}
      <div className="flex flex-wrap gap-2">
        <Button
          type="button" variant="outline" size="sm" disabled={!canAdd}
          onClick={() => onChange([...scopes, { building: buildings[0], system: systems[0] }])}
        >
          <Plus aria-hidden />
          {t('scope.add')}
        </Button>
        {!isAll && (
          <Button type="button" variant="outline" size="sm" disabled={disabled} onClick={() => onChange([{ building: null, system: null }])}>
            <Globe aria-hidden />
            {t('scope.allowAll')}
          </Button>
        )}
      </div>
    </div>
  )
}
