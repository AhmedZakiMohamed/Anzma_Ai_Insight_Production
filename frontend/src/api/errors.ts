export class ApiError extends Error {
  readonly status: number
  readonly code: string
  /** Seconds from the Retry-After header (429), when the server sent one. */
  readonly retryAfter?: number
  /** Per-field messages of a 422 (`detail.fields`: field name to a fixed, value-free sentence). */
  readonly fields?: Record<string, string>
  constructor(status: number, code: string, message: string, retryAfter?: number, fields?: Record<string, string>) {
    super(message)
    this.retryAfter = retryAfter
    this.fields = fields
    this.name = 'ApiError'
    this.status = status
    this.code = code
  }
}

export const isApiError = (e: unknown): e is ApiError => e instanceof ApiError
export const isUnauthorized = (e: unknown) => isApiError(e) && e.status === 401
export const isForbidden = (e: unknown) => isApiError(e) && e.status === 403

/** Pydantic 422 detail: `[{type, loc, msg, input, ctx}]`. Only `loc` and `msg` are read; `input` and `ctx` are never shown. */
function arrayDetailMessage(items: unknown[]): string {
  const lines = items.slice(0, 3).map((it) => {
    if (typeof it === 'string') return it
    if (!it || typeof it !== 'object') return ''
    const { msg, loc } = it as { msg?: unknown; loc?: unknown }
    if (typeof msg !== 'string' || !msg) return ''
    const path = Array.isArray(loc)
      ? loc.filter((p) => p !== 'body' && (typeof p === 'string' || typeof p === 'number')).join(' ')
      : ''
    return (path ? `${path}: ${msg}` : msg).slice(0, 200)
  })
  return lines.filter(Boolean).join('; ') + (items.length > 3 ? '; ...' : '')
}

/** Parses the backend error body: `{detail:{code,message}}`, a plain string detail, or an array of validation items. */
export async function parseApiError(res: Response): Promise<ApiError> {
  let code = 'HTTP_' + res.status
  let message = res.statusText
  let fields: Record<string, string> | undefined
  try {
    const body = (await res.json()) as { detail?: { code?: string; message?: string } | string | unknown[] }
    if (Array.isArray(body.detail)) {
      message = arrayDetailMessage(body.detail).replace(/^; \.\.\.$/, '') || message
    } else if (body.detail && typeof body.detail === 'object') {
      code = body.detail.code ?? code
      message = body.detail.message ?? message
      const f = (body.detail as { fields?: unknown }).fields
      if (f && typeof f === 'object') fields = Object.fromEntries(Object.entries(f).filter(([, v]) => typeof v === 'string').map(([k, v]) => [k, String(v).slice(0, 300)]))
    } else if (typeof body.detail === 'string') {
      message = body.detail
    }
  } catch {
    /* non-JSON body: keep status text */
  }
  const wait = Number(res.headers.get('Retry-After'))
  return new ApiError(res.status, code, message, Number.isFinite(wait) && wait > 0 ? Math.ceil(wait) : undefined, fields)
}
