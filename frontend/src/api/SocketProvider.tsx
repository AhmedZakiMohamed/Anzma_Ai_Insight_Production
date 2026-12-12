import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { mergeAlertIntoCache } from './alertCache'
import { useModules } from './hooks/useModules'
import { LiveAlertsContext } from './hooks/useLiveAlerts'
import { normalizeAlert, type Alert } from './normalize'
import { openAlertSocket, type ConnectionState } from './socket'

const PENDING_CAP = 500
const HIGHLIGHT_MS = 3000

/** Owns the one alerts socket for the signed-in shell. Unmounting (logout) disconnects it. */
export function SocketProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<ConnectionState>('connecting')
  const [pending, setPending] = useState<Alert[]>([])
  const [attempt, setAttempt] = useState(0)
  const [highlighted, setHighlighted] = useState<ReadonlySet<number>>(new Set())
  const qc = useQueryClient()
  const { isModuleEnabled } = useModules()
  const alertsOn = isModuleEnabled('alerts')
  const timers = useRef(new Map<number, ReturnType<typeof setTimeout>>())
  const listeners = useRef(new Set<(a: Alert) => void>())

  useEffect(() => {
    // Alerts module off: no socket and no backfill.
    if (!alertsOn) return
    return openAlertSocket({
        onState: setState,
        onAlert: (raw) => {
          const a = normalizeAlert(raw)
          mergeAlertIntoCache(qc, a)
          setPending((p) => [...p, a].slice(-PENDING_CAP))
          setHighlighted((h) => new Set(h).add(a.id))
          clearTimeout(timers.current.get(a.id))
          timers.current.set(
            a.id,
            setTimeout(() => {
              timers.current.delete(a.id)
              setHighlighted((h) => {
                const n = new Set(h)
                n.delete(a.id)
                return n
              })
            }, HIGHLIGHT_MS),
          )
          listeners.current.forEach((fn) => fn(a))
        },
      })
  }, [attempt, qc, alertsOn])

  useEffect(() => {
    const t = timers.current
    return () => t.forEach(clearTimeout)
  }, [])

  const clearPending = useCallback(() => setPending([]), [])
  const subscribe = useCallback((fn: (a: Alert) => void) => {
    listeners.current.add(fn)
    return () => void listeners.current.delete(fn)
  }, [])
  const retry = useCallback(() => setAttempt((n) => n + 1), [])
  const value = useMemo(
    () => ({ state, pending, highlighted, clearPending, retry, subscribe }),
    [state, pending, highlighted, clearPending, retry, subscribe],
  )

  return <LiveAlertsContext.Provider value={value}>{children}</LiveAlertsContext.Provider>
}
