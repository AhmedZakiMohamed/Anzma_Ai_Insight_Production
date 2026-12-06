export class ApiError extends Error {
  readonly status: number
  readonly code: string
  constructor(status: number, code: string, message: string) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
  }
}

export const isApiError = (e: unknown): e is ApiError => e instanceof ApiError
export const isUnauthorized = (e: unknown) => isApiError(e) && e.status === 401
export const isForbidden = (e: unknown) => isApiError(e) && e.status === 403

/** Parses the backend error body `{detail:{code,message}}`. */
export async function parseApiError(res: Response): Promise<ApiError> {
  let code = 'HTTP_' + res.status
  let message = res.statusText
  try {
    const body = (await res.json()) as { detail?: { code?: string; message?: string } | string }
    if (body.detail && typeof body.detail === 'object') {
      code = body.detail.code ?? code
      message = body.detail.message ?? message
    } else if (typeof body.detail === 'string') {
      message = body.detail
    }
  } catch {
    /* non-JSON body: keep status text */
  }
  return new ApiError(res.status, code, message)
}
