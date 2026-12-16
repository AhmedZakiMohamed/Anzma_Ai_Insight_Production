/** Scope pair from /auth/me effective.scopes: building ID plus display-only building code (admin endpoints use codes). null on a dimension = all of it (unrestricted administrator). */
export interface AuthMeScope {
  building_id: number | null
  /** Display only; null = all buildings. */
  building_code: string | null
  system_type_code: string | null
}

/** Real GET /auth/me (sample-verified). */
export interface AuthMeUser {
  kind: string
  user_id: number
  email: string
  /** Nullable in the schema: tolerate null. */
  display_name: string | null
  /** Raw user record; its keys are not modelled. */
  user?: Record<string, unknown>
  /** Role names, e.g. ["Administrator"]. */
  roles?: string[] | null
  effective?: {
    /** Permission codes; "*" means everything. */
    permissions?: string[] | null
    scopes?: AuthMeScope[] | null
  }
  /** DRAFT, not in the contract: absent or null means every module is enabled. */
  enabledModules?: string[] | null
  /** DRAFT, not in the contract: anything other than "local" means the password is managed elsewhere. Absent = local. */
  auth_provider?: string | null
}

/** When the backend has auth disabled, /auth/me is only this. */
export interface AuthMeAnonymous {
  kind: 'anonymous'
  auth_disabled: true
}

export type AuthMe = AuthMeUser | AuthMeAnonymous
