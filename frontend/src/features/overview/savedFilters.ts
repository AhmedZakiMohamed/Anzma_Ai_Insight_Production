import { useCallback } from 'react'
import { useSearchParams } from 'react-router'
import { SYSTEM_TYPES, systemFromDb, type LayoutFilters } from '@/api/normalize'
import { DEFAULT_HOURS } from '@/components/filters/useDashboardParams'

/**
 * Filter precedence on a dashboard: a widget's own settings, then the filters in the address, then the dashboard's saved filters,
 * then the system defaults. The address is the single source the widgets read, so a dashboard's saved filters are written into it when it
 * is opened (`missing`: only the keys the address does not already set) or after they were edited and saved (`all`: the saved
 * filters replace the three keys; `leaveCustomize` also leaves customize mode in the SAME address change, because two back-to-back
 * search-param updates would overwrite each other). Anything the user changes in the filter bar afterwards simply changes the address.
 */
export function useApplySavedFilters() {
  const [, setParams] = useSearchParams()
  return useCallback((saved: LayoutFilters, mode: 'missing' | 'all', leaveCustomize = false) => {
    setParams((prev) => {
      const p = new URLSearchParams(prev)
      let changed = false
      if (leaveCustomize && p.has('customize')) { p.delete('customize'); changed = true }
      const put = (key: string, value: string | undefined) => {
        if (mode === 'missing' && (p.has(key) || value === undefined)) return
        if ((p.get(key) ?? undefined) === value) return
        if (value === undefined) p.delete(key)
        else p.set(key, value)
        changed = true
      }
      put('hours', saved.hours && saved.hours !== DEFAULT_HOURS ? String(saved.hours) : undefined)
      put('building', saved.buildingCode)
      const system = saved.systemCode ? systemFromDb(saved.systemCode) : undefined
      put('system', system && SYSTEM_TYPES.includes(system) ? system : undefined)
      return changed ? p : prev
    }, { replace: true })
  }, [setParams])
}
