import { useCallback, useMemo } from 'react'
import { useSearchParams } from 'react-router'
import { ACCESS_GRANTED_ACTION, type AuditFilters } from '@/api/normalize'

export const PAGE_SIZES = [25, 50, 100] as const
const DEFAULT_LIMIT = 50
const DATE = /^\d{4}-\d{2}-\d{2}$/

const posInt = (raw: string | null) => {
  const n = Number(raw)
  return raw !== null && Number.isInteger(n) && n > 0 ? n : undefined
}
const text = (raw: string | null) => (raw ?? '').trim().slice(0, 100) || undefined
const day = (raw: string | null) => (raw && DATE.test(raw) && !Number.isNaN(Date.parse(raw)) ? raw : undefined)

type Patch = Partial<Omit<AuditFilters, 'excludeAction'>> & { audit?: number | null; compact?: boolean; hideAccess?: boolean }
const FILTER_KEYS = ['action', 'actorId', 'targetType', 'targetId', 'after', 'before', 'limit', 'hideAccess'] as const

/** All audit-screen state lives in the URL, so every filtered view is a link: filters, dates, paging, density and the open entry. */
export function useAuditParams() {
  const [params, setParams] = useSearchParams()
  const sp = params.toString()

  const state = useMemo(() => {
    const p = new URLSearchParams(sp)
    const requested = posInt(p.get('limit'))
    const action = text(p.get('action'))
    // Hidden unless `?access=show`. Filtering on the access action itself would always be empty, so the exclusion is dropped then.
    const hideAccess = p.get('access') !== 'show'
    const accessConflict = action === ACCESS_GRANTED_ACTION
    const filters: AuditFilters = {
      action,
      excludeAction: hideAccess && !accessConflict ? [ACCESS_GRANTED_ACTION] : undefined,
      actorId: posInt(p.get('actor_user_id')),
      targetType: text(p.get('target_type')),
      targetId: text(p.get('target_id')),
      after: day(p.get('after')),
      before: day(p.get('before')),
      limit: PAGE_SIZES.find((n) => n === requested) ?? DEFAULT_LIMIT,
      offset: Number(p.get('offset')) > 0 ? Math.floor(Number(p.get('offset'))) : 0,
    }
    return { filters, auditId: posInt(p.get('audit')), compact: p.get('density') === 'compact', hideAccess, accessConflict }
  }, [sp])

  const update = useCallback(
    (patch: Patch) => {
      setParams((prev) => {
        const next = new URLSearchParams(prev)
        const set = (k: string, v: string | number | undefined | null) =>
          v === undefined || v === null || v === '' ? next.delete(k) : next.set(k, String(v))
        if ('action' in patch) set('action', patch.action)
        if ('actorId' in patch) set('actor_user_id', patch.actorId)
        if ('targetType' in patch) set('target_type', patch.targetType)
        if ('targetId' in patch) set('target_id', patch.targetId)
        if ('after' in patch) set('after', patch.after)
        if ('before' in patch) set('before', patch.before)
        if ('limit' in patch) set('limit', patch.limit === DEFAULT_LIMIT ? undefined : patch.limit)
        if ('offset' in patch) set('offset', patch.offset || undefined)
        if ('hideAccess' in patch) set('access', patch.hideAccess ? undefined : 'show')
        if ('audit' in patch) set('audit', patch.audit)
        if ('compact' in patch) set('density', patch.compact ? 'compact' : undefined)
        if (!('offset' in patch) && FILTER_KEYS.some((k) => k in patch)) next.delete('offset')
        return next
      }, { replace: !('audit' in patch) })
    },
    [setParams],
  )

  const clearFilters = useCallback(
    () => update({ action: undefined, actorId: undefined, targetType: undefined, targetId: undefined, after: undefined, before: undefined }),
    [update],
  )
  const f = state.filters
  const activeCount = [f.action, f.actorId, f.targetType, f.targetId, f.after, f.before].filter((v) => v !== undefined).length

  return { ...state, active: activeCount > 0, activeCount, update, clearFilters }
}
