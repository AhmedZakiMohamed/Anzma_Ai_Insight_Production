import { io } from 'socket.io-client'
import type { RawAlert } from './models/alert_detail'
import { fetchAlertsAfter, fetchLatestAlertId } from './alertStream'
import { isApiError } from './errors'
import { isMock } from '@/mocks/mode'
import { openMockAlertSocket } from '@/mocks/alerts'

export type ConnectionState = 'connecting' | 'live' | 'reconnecting' | 'offline' | 'forbidden' | 'unavailable'

interface Handlers {
  onState: (s: ConnectionState) => void
  onAlert: (a: RawAlert) => void
}

const SEEN_CAP = 2000
const RETRY_MIN = 1000
const RETRY_MAX = 30_000

let active: (() => void) | null = null

/** Closes the one live socket, if any (used on logout). */
export function closeAlertSocket() {
  active?.()
}

/**
 * Opens the single alerts socket (same origin, session cookie, no token in JS).
 * On every connect: backfill from the last seen alert id, then rely on `new_alert`.
 * Reconnect backoff is exponential (socket.io); a refused or revoked socket is not retried.
 */
export function openAlertSocket({ onState, onAlert }: Handlers): () => void {
  closeAlertSocket()
  if (isMock('alerts')) {
    const stopMock = openMockAlertSocket({ onState, onAlert })
    const closeMock = () => {
      stopMock()
      if (active === closeMock) active = null
    }
    active = closeMock
    return closeMock
  }
  const socket = io({ withCredentials: true, reconnectionDelay: RETRY_MIN, reconnectionDelayMax: RETRY_MAX })
  const seen = new Set<number>()
  let lastId: number | null = null
  let closed = false
  let everLive = false
  let retryMs = RETRY_MIN
  let retryTimer: ReturnType<typeof setTimeout> | undefined
  let run = 0

  const emit = (a: RawAlert) => {
    if (typeof a?.id !== 'number' || seen.has(a.id)) return
    seen.add(a.id)
    if (seen.size > SEEN_CAP) seen.delete(seen.values().next().value as number)
    lastId = Math.max(lastId ?? 0, a.id)
    onAlert(a)
  }

  const stop = (s: 'forbidden' | 'unavailable') => {
    closed = true
    clearTimeout(retryTimer)
    socket.disconnect()
    onState(s)
  }
  const stopForbidden = () => stop('forbidden')

  async function backfill() {
    const mine = ++run
    onState(everLive ? 'reconnecting' : 'connecting')
    try {
      if (lastId === null) lastId = (await fetchLatestAlertId()).latest_event_id
      let after = lastId
      for (;;) {
        const page = await fetchAlertsAfter(after)
        if (closed || mine !== run) return
        page.items.forEach(emit)
        if (!page.has_more || page.next_after_id <= after) break
        after = page.next_after_id
      }
      everLive = true
      retryMs = RETRY_MIN
      onState('live')
    } catch (e) {
      if (closed || mine !== run) return
      if (isApiError(e) && e.status === 403) return stopForbidden()
      onState('reconnecting')
      retryTimer = setTimeout(() => void backfill(), retryMs)
      retryMs = Math.min(retryMs * 2, RETRY_MAX)
    }
  }

  /** Classify a failed connection: only a 403 is a permission failure; REST reachable means the socket was refused. */
  async function classify() {
    try {
      await fetchLatestAlertId()
      if (!closed) stop('unavailable')
    } catch (e) {
      if (closed) return
      if (isApiError(e) && e.status === 403) return stopForbidden()
      onState('offline')
    }
  }

  socket.on('connect', () => {
    clearTimeout(retryTimer)
    void backfill()
  })
  socket.on('new_alert', (a: RawAlert) => emit(a))
  socket.on('disconnect', (reason) => {
    if (closed) return
    run++
    clearTimeout(retryTimer)
    // The server only drops a socket itself when it revokes it.
    if (import.meta.env.DEV) console.warn('[alerts socket] disconnect:', reason)
    if (reason === 'io server disconnect') void classify()
    else onState('reconnecting')
  })
  socket.on('connect_error', (err) => {
    if (import.meta.env.DEV) console.warn('[alerts socket] connect_error:', err.message)
    if (!closed) void classify()
  })

  const close = () => {
    closed = true
    clearTimeout(retryTimer)
    socket.removeAllListeners()
    socket.disconnect()
    if (active === close) active = null
  }
  active = close
  onState('connecting')
  return close
}
