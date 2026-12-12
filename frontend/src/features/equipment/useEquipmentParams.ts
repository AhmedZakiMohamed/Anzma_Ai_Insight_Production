import { useCallback, useMemo } from 'react'
import { useSearchParams } from 'react-router'
import type { HealthStatus } from '@/api/normalize'

export const HEALTH_STATUSES: HealthStatus[] = ['critical', 'warning', 'unknown', 'ok']
export const SORT_KEYS = ['status', 'name', 'system', 'location', 'activeCriticals', 'events', 'lastSeen'] as const
export type SortKey = (typeof SORT_KEYS)[number]
export type SortDir = 'asc' | 'desc'
export const PAGE_SIZES = [25, 50, 100] as const
const DEFAULT_LIMIT = 50
export const DEFAULT_SORT: { key: SortKey; dir: SortDir } = { key: 'status', dir: 'asc' }

const pick = <T extends string>(raw: string | null, allowed: readonly T[]) => allowed.find((a) => a === raw)

export interface EquipmentParams {
  status?: HealthStatus
  q: string
  sort: { key: SortKey; dir: SortDir }
  limit: number
  offset: number
}
type Patch = Partial<EquipmentParams> & { asset?: number | null; compact?: boolean }

/** Local equipment state in the URL (the global hours/system/building live in useDashboardParams). Defaults are omitted. */
export function useEquipmentParams() {
  const [params, setParams] = useSearchParams()
  const sp = params.toString()

  const state = useMemo(() => {
    const p = new URLSearchParams(sp)
    const limit = Number(p.get('limit'))
    const asset = Number(p.get('asset'))
    const offset = Number(p.get('offset'))
    const filters: EquipmentParams = {
      status: pick(p.get('status'), HEALTH_STATUSES),
      q: (p.get('q') ?? '').trim(),
      sort: {
        key: pick(p.get('sort'), SORT_KEYS) ?? DEFAULT_SORT.key,
        dir: pick(p.get('dir'), ['asc', 'desc'] as const) ?? (pick(p.get('sort'), SORT_KEYS) ? 'asc' : DEFAULT_SORT.dir),
      },
      limit: PAGE_SIZES.find((n) => n === limit) ?? DEFAULT_LIMIT,
      offset: Number.isInteger(offset) && offset > 0 ? offset : 0,
    }
    return {
      filters,
      assetId: Number.isInteger(asset) && asset > 0 ? asset : undefined,
      compact: p.get('density') === 'compact',
    }
  }, [sp])

  const update = useCallback(
    (patch: Patch) => {
      setParams((prev) => {
        const next = new URLSearchParams(prev)
        const set = (k: string, v: string | number | undefined | null) =>
          v === undefined || v === null || v === '' ? next.delete(k) : next.set(k, String(v))
        if ('status' in patch) set('status', patch.status)
        if ('q' in patch) set('q', patch.q)
        if ('sort' in patch && patch.sort) {
          const isDefault = patch.sort.key === DEFAULT_SORT.key && patch.sort.dir === DEFAULT_SORT.dir
          set('sort', isDefault ? undefined : patch.sort.key)
          set('dir', isDefault || patch.sort.dir === 'asc' ? undefined : patch.sort.dir)
        }
        if ('limit' in patch) set('limit', patch.limit === DEFAULT_LIMIT ? undefined : patch.limit)
        if ('offset' in patch) set('offset', patch.offset || undefined)
        if ('asset' in patch) set('asset', patch.asset)
        if ('compact' in patch) set('density', patch.compact ? 'compact' : undefined)
        // Filter, search, sort or page-size changes go back to the first page unless offset is given.
        if (!('offset' in patch) && ('status' in patch || 'q' in patch || 'sort' in patch || 'limit' in patch))
          next.delete('offset')
        return next
      }, { replace: !('asset' in patch) })
    },
    [setParams],
  )

  const clearFilters = useCallback(() => update({ status: undefined, q: '' }), [update])
  const active = !!(state.filters.status || state.filters.q)

  return { ...state, active, update, clearFilters }
}
