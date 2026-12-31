import { ApiError, parseApiError } from './errors'
import { keys } from './keys'
import { queryClient } from './queryClient'

type Options = Omit<RequestInit, 'body'> & { body?: unknown; query?: Record<string, string | number | string[] | undefined> }

function buildUrl(path: string, query?: Options['query']) {
  if (!query) return path
  const qs = new URLSearchParams()
  for (const [k, v] of Object.entries(query)) {
    if (Array.isArray(v)) v.forEach((x) => qs.append(k, x))
    else if (v !== undefined) qs.set(k, String(v))
  }
  const s = qs.toString()
  return s ? `${path}?${s}` : path
}

// Endpoints where a 401 is an answer for the form, not an expired session (no redirect, no cache wipe).
const NO_REDIRECT_401 = new Set(['/auth/login', '/auth/logout', '/auth/me', '/auth/forgot-password', '/auth/reset-password', '/auth/accept-invite'])

function redirectToLogin() {
  queryClient.removeQueries({ predicate: (q) => q.queryKey[0] !== keys.auth.all[0] })
  queryClient.setQueryData(keys.auth.me, null)
  const { pathname, search } = window.location
  // Already on a public auth page: stay (no loop).
  if (/^\/(login|forgot-password|reset-password|accept-invite|accept-invitation)(\/|$)/.test(pathname)) return
  const base = import.meta.env?.BASE_URL ?? '/'  // '/console/' in the built product, '/' in dev
  window.location.assign(`${base}login?next=${encodeURIComponent('/' + pathname.slice(base.length) + search)}`)
}

/** The only place that calls fetch. */
export async function request<T>(path: string, opts: Options = {}): Promise<T> {
  const { body, query, headers, ...rest } = opts
  let res: Response
  try {
    res = await fetch(buildUrl(path, query), {
      credentials: 'include',
      ...rest,
      headers: {
        Accept: 'application/json',
        ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}),
        ...headers,
      },
      body: body !== undefined ? JSON.stringify(body) : undefined,
    })
  } catch (e) {
    // A caller-initiated abort (AbortController) is not a network failure: let it through untouched so callers can tell them apart.
    if (e instanceof DOMException && e.name === 'AbortError') throw e
    throw new ApiError(0, 'NETWORK_ERROR', 'Cannot reach the server.')
  }
  if (!res.ok) {
    const err = await parseApiError(res)
    // Wrong credentials on login is a form error, not an expired session. (A wrong current password on change-password is a 403, so a 401 there is an expired session and redirects.)
    if (res.status === 401 && !NO_REDIRECT_401.has(path)) redirectToLogin()
    throw err
  }
  if (res.status === 204) return undefined as T
  const text = await res.text()
  return (text ? JSON.parse(text) : undefined) as T
}
