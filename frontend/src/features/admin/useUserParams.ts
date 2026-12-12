import { useCallback, useMemo } from 'react'
import { useSearchParams } from 'react-router'
import { USER_STATUSES, type UserFilters, type UserStatus } from '@/api/normalize'

export const PAGE_SIZES = [25, 50, 100] as const
export const USER_TABS = ['profile', 'access', 'activity'] as const
export type UserTab = (typeof USER_TABS)[number]
const DEFAULT_LIMIT = 50

const pick = <T extends string>(raw: string | null, allowed: readonly T[]) => allowed.find((a) => a === raw)
const posInt = (raw: string | null) => {
  const n = Number(raw)
  return raw !== null && Number.isInteger(n) && n > 0 ? n : undefined
}

type Patch = Partial<UserFilters> & { user?: number | null; tab?: UserTab; compact?: boolean }

/** Users-screen state in the URL: search, status chip, paging, density, the open drawer (?user=ID) and its tab. */
export function useUserParams() {
  const [params, setParams] = useSearchParams()
  const sp = params.toString()

  const state = useMemo(() => {
    const p = new URLSearchParams(sp)
    const requested = posInt(p.get('limit'))
    const filters: UserFilters = {
      q: (p.get('q') ?? '').trim().slice(0, 100),
      status: pick<UserStatus>(p.get('status'), USER_STATUSES),
      limit: PAGE_SIZES.find((n) => n === requested) ?? DEFAULT_LIMIT,
      offset: Number(p.get('offset')) > 0 ? Math.floor(Number(p.get('offset'))) : 0,
    }
    return { filters, userId: posInt(p.get('user')), tab: pick<UserTab>(p.get('tab'), USER_TABS) ?? 'profile', compact: p.get('density') === 'compact' }
  }, [sp])

  const update = useCallback(
    (patch: Patch) => {
      setParams((prev) => {
        const next = new URLSearchParams(prev)
        const set = (k: string, v: string | number | undefined | null) =>
          v === undefined || v === null || v === '' ? next.delete(k) : next.set(k, String(v))
        if ('q' in patch) set('q', patch.q)
        if ('status' in patch) set('status', patch.status)
        if ('limit' in patch) set('limit', patch.limit === DEFAULT_LIMIT ? undefined : patch.limit)
        if ('offset' in patch) set('offset', patch.offset || undefined)
        if ('user' in patch) { set('user', patch.user); if (patch.user === null) next.delete('tab') }
        if ('tab' in patch) set('tab', patch.tab === 'profile' ? undefined : patch.tab)
        if ('compact' in patch) set('density', patch.compact ? 'compact' : undefined)
        if (!('offset' in patch) && ('q' in patch || 'status' in patch || 'limit' in patch)) next.delete('offset')
        return next
      }, { replace: !('user' in patch && patch.user !== null) })
    },
    [setParams],
  )

  const clearFilters = useCallback(() => update({ q: '', status: undefined }), [update])
  const active = !!(state.filters.q || state.filters.status)
  return { ...state, active, update, clearFilters }
}
