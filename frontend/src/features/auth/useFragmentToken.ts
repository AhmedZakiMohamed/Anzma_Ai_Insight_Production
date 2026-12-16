import { useCallback, useEffect, useState } from 'react'

/**
 * Reads `#token=<raw>` once into memory and removes the fragment from the address bar right away.
 * The token lives only in this state (not in storage, query keys, logs, messages or URLs); `clear` drops it.
 */
export function useFragmentToken(): [string | undefined, () => void] {
  const [token, setToken] = useState(() => new URLSearchParams(window.location.hash.slice(1)).get('token') || undefined)
  useEffect(() => {
    if (window.location.hash) {
      // Keep router state and query string; drop only the fragment.
      window.history.replaceState(window.history.state, '', window.location.pathname + window.location.search)
    }
  }, [])
  const clear = useCallback(() => setToken(undefined), [])
  return [token, clear]
}
