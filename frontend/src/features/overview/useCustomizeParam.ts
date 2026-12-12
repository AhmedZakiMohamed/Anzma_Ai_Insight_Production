import { useCallback } from 'react'
import { useSearchParams } from 'react-router'

/** Customize mode lives in the URL (`?customize=1`); toggling replaces the history entry. */
export function useCustomizeParam(): [boolean, (on: boolean) => void] {
  const [params, setParams] = useSearchParams()
  const on = params.get('customize') === '1'
  const set = useCallback(
    (next: boolean) => setParams((prev) => {
      const p = new URLSearchParams(prev)
      if (next) p.set('customize', '1')
      else p.delete('customize')
      return p
    }, { replace: true }),
    [setParams],
  )
  return [on, set]
}
