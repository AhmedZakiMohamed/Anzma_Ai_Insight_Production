import { systemDbLabel, type Scope } from '@/api/normalize'
import { t, tf } from '@/lib/i18n'

export type ScopeKind = 'none' | 'all' | 'limited'

/** Three different states: empty list = no data access; a (null, null) pair = everything; anything else is limited. */
export const scopeKind = (scopes: Scope[]): ScopeKind =>
  scopes.length === 0 ? 'none' : scopes.some((s) => s.building === null && s.system === null) ? 'all' : 'limited'

export const buildingLabel = (code: string | null, names?: Map<string, string>) => (code === null ? t('scope.allBuildings') : names?.get(code) ?? code)
export const systemLabel = (code: string | null) => (code === null ? t('scope.allSystems') : systemDbLabel(code))
export const scopeLabel = (s: Scope, names?: Map<string, string>) =>
  tf('scope.pair', { building: buildingLabel(s.building, names), system: systemLabel(s.system) })
