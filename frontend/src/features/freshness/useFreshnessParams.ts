import { useCallback, useMemo } from 'react'
import { useSearchParams } from 'react-router'
import { FRESHNESS_STATES, GAP_STATUSES, type FreshnessState, type GapStatus } from '@/api/normalize'

export const TABS = ['freshness', 'liveness', 'gaps'] as const
export type Tab = (typeof TABS)[number]
export const PAGE_SIZES = [25, 50, 100] as const
const DEFAULT_LIMIT = 100
const DEFAULT_STATUS: GapStatus = 'open'

const pick = <T extends string>(raw: string | null, allowed: readonly T[]) => allowed.find((a) => a === raw)

interface Patch {
  tab?: Tab
  state?: FreshnessState
  status?: GapStatus
  q?: string
  limit?: number
  offset?: number
  compact?: boolean
  /** Series key of the open freshness drawer. */
  asset?: string | null
  /** Gap key of the open gap drawer. */
  gap?: string | null
}

/** Local Freshness screen state in the URL (system and building live in useDashboardParams). Defaults are omitted. */
export function useFreshnessParams() {
  const [params, setParams] = useSearchParams()
  const sp = params.toString()

  const state = useMemo(() => {
    const p = new URLSearchParams(sp)
    const limit = Number(p.get('limit'))
    const offset = Number(p.get('offset'))
    return {
      tab: pick(p.get('tab'), TABS) ?? 'freshness',
      state: pick(p.get('state'), FRESHNESS_STATES),
      status: pick(p.get('status'), GAP_STATUSES) ?? DEFAULT_STATUS,
      q: (p.get('q') ?? '').trim(),
      limit: PAGE_SIZES.find((n) => n === limit) ?? DEFAULT_LIMIT,
      offset: Number.isInteger(offset) && offset > 0 ? offset : 0,
      compact: p.get('density') === 'compact',
      asset: p.get('asset') || undefined,
      gap: p.get('gap') || undefined,
    }
  }, [sp])

  const update = useCallback(
    (patch: Patch) => {
      setParams((prev) => {
        const next = new URLSearchParams(prev)
        const set = (k: string, v: string | number | undefined | null) =>
          v === undefined || v === null || v === '' ? next.delete(k) : next.set(k, String(v))
        if ('tab' in patch) {
          set('tab', patch.tab === 'freshness' ? undefined : patch.tab)
          // Drawers and the state chip belong to one tab; a new tab starts on its first page.
          next.delete('asset'); next.delete('gap'); next.delete('offset')
          if (patch.tab !== 'freshness') next.delete('state')
        }
        if ('state' in patch) set('state', patch.state)
        if ('status' in patch) set('status', patch.status === DEFAULT_STATUS ? undefined : patch.status)
        if ('q' in patch) set('q', patch.q)
        if ('limit' in patch) set('limit', patch.limit === DEFAULT_LIMIT ? undefined : patch.limit)
        if ('offset' in patch) set('offset', patch.offset || undefined)
        if ('asset' in patch) set('asset', patch.asset)
        if ('gap' in patch) set('gap', patch.gap)
        if ('compact' in patch) set('density', patch.compact ? 'compact' : undefined)
        if (!('offset' in patch) && ('state' in patch || 'status' in patch || 'q' in patch || 'limit' in patch))
          next.delete('offset')
        return next
      // Opening a drawer or switching tab adds a history entry (Back closes the drawer); filters replace.
      }, { replace: !patch.asset && !patch.gap && !('tab' in patch) })
    },
    [setParams],
  )

  const clearFilters = useCallback(() => update({ state: undefined, q: '' }), [update])
  const resetPage = useCallback(() => update({ offset: 0 }), [update])
  return { ...state, update, clearFilters, resetPage }
}
