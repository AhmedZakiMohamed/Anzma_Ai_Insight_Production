import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { LiveAlertsContext } from './hooks/useLiveAlerts'
import { normalizeAlert, type Alert } from './normalize'
import { openAlertSocket, type ConnectionState } from './socket'

const PENDING_CAP = 500

/** Owns the one alerts socket for the signed-in shell. Unmounting (logout) disconnects it. */
export function SocketProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<ConnectionState>('connecting')
  const [pending, setPending] = useState<Alert[]>([])
  const [attempt, setAttempt] = useState(0)
  const listeners = useRef(new Set<(a: Alert) => void>())

  useEffect(
    () =>
      openAlertSocket({
        onState: setState,
        onAlert: (raw) => {
          const a = normalizeAlert(raw)
          setPending((p) => [...p, a].slice(-PENDING_CAP))
          listeners.current.forEach((fn) => fn(a))
        },
      }),
    [attempt],
  )

  const clearPending = useCallback(() => setPending([]), [])
  const subscribe = useCallback((fn: (a: Alert) => void) => {
    listeners.current.add(fn)
    return () => void listeners.current.delete(fn)
  }, [])
  const retry = useCallback(() => setAttempt((n) => n + 1), [])
  const value = useMemo(
    () => ({ state, pending, clearPending, retry, subscribe }),
    [state, pending, clearPending, retry, subscribe],
  )

  return <LiveAlertsContext.Provider value={value}>{children}</LiveAlertsContext.Provider>
}
