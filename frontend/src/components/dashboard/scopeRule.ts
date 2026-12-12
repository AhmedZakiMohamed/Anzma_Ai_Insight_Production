/** One entry of a widget's catalogue scope. A scope is a PAIR: a building and a system that belong together; null means "any". */
export interface ScopePair { buildingCode: string | null; systemCode: string | null }

/**
 * The server rule (allows_scope). A choice (building B or none, system S or none) is allowed iff SOME scope pair (b, s) has
 *   (b is null OR B is set and b == B) AND (s is null OR S is set and s == S).
 * Choosing neither is always allowed. Building-only needs a pair whose system is null (or building null); system-only needs a
 * pair whose building is null (or system null). Dimensions are never checked independently.
 */
export function scopeAllows(scopes: ScopePair[], building?: string, system?: string): boolean {
  if (!building && !system) return true
  return scopes.some(
    (s) => (s.buildingCode === null || (!!building && s.buildingCode === building)) && (s.systemCode === null || (!!system && s.systemCode === system)),
  )
}

/** Buildings B with (B, no system) allowed; "any building" only when (none, current system) is allowed. */
export function buildingChoices<O extends { value: string }>(scopes: ScopePair[], all: O[], currentSystem?: string) {
  return { options: all.filter((o) => scopeAllows(scopes, o.value, undefined)), anyAllowed: scopeAllows(scopes, undefined, currentSystem) }
}

/** Systems S with (current building, S) allowed. */
export const systemChoices = <O extends { value: string }>(scopes: ScopePair[], all: O[], currentBuilding?: string) =>
  all.filter((o) => scopeAllows(scopes, currentBuilding, o.value))

export type ScopeKey = 'buildingCode' | 'systemCode'

/** Sets one key; if that makes the pair invalid, the other key goes back to "dashboard filter" and is reported in `reset`. */
export function chooseScope<C extends { buildingCode?: string; systemCode?: string }>(scopes: ScopePair[], config: C, key: ScopeKey, value: string | undefined): { config: C; reset?: ScopeKey } {
  const next = { ...config, [key]: value }
  if (scopeAllows(scopes, next.buildingCode, next.systemCode)) return { config: next }
  const other: ScopeKey = key === 'buildingCode' ? 'systemCode' : 'buildingCode'
  return { config: { ...next, [other]: undefined }, reset: other }
}
