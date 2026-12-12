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

function redirectToLogin() {
  queryClient.removeQueries({ predicate: (q) => q.queryKey[0] !== keys.auth.all[0] })
  queryClient.setQueryData(keys.auth.me, null)
  const { pathname, search } = window.location
  if (pathname.startsWith('/login')) return
  window.location.assign(`/login?next=${encodeURIComponent(pathname + search)}`)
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
  } catch {
    throw new ApiError(0, 'NETWORK_ERROR', 'Cannot reach the server.')
  }
  if (!res.ok) {
    const err = await parseApiError(res)
    // Wrong credentials on login (or a wrong current password on change-password) is a form error, not an expired session.
    if (res.status === 401 && path !== '/auth/login' && path !== '/auth/me' && path !== '/auth/change-password') redirectToLogin()
    throw err
  }
  if (res.status === 204) return undefined as T
  const text = await res.text()
  return (text ? JSON.parse(text) : undefined) as T
}
