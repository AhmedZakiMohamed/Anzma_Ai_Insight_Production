// GET responses are sample-verified (contract/samples/real, Stage 2); writes are request schema from OpenAPI, response not verified.
export interface RawPerm {
  permission_code: string
  category: string
  description: string | null
  is_sensitive: boolean
}
/** ADMIN scope (roles, user access): building CODES. null on a dimension = ALL of it. An empty list = NO data access. For /auth/me ids see AuthMeScope. */
export interface RawScope {
  building_code: string | null
  system_type_code: string | null
}
export interface RawRole {
  role_id: number
  name: string
  description: string | null
  is_system: boolean
  created_at: string | null
  permission_codes: string[]
  scopes: RawScope[]
}
export interface RawRolesList {
  items: RawRole[]
  count: number
  permission_catalogue: RawPerm[]
}
/** GET /admin/permissions: `items` is the flat list, `groups` the same permissions by category. Not called today (GET /admin/roles carries the catalogue). */
export interface RawPermissionsList {
  items: RawPerm[]
  count: number
  groups: { category: string; items: RawPerm[] }[]
}
export interface RawUser {
  user_id: number
  email: string
  display_name: string | null
  /** Sample only shows "active"; pending/disabled are assumed from the code. */
  status: string
  expires_at: string | null
  created_at: string | null
  last_login_at: string | null
  roles: { role_id: number; name: string }[]
  can_disable: boolean
  can_delete: boolean
  /** Deleting the account deletes these dashboards (and every share of them). */
  dashboards_owned: number
  dashboards_shared: number
  disabled_at: string | null
}
export interface RawUsersList {
  items: RawUser[]
  total: number
  limit: number
  offset: number
  next_offset: number | null
}
export interface RawScopeOptions {
  buildings: { building_id: number; building_code: string | null; name: string | null }[]
  system_types: { code: string }[]
}
export interface RawUserAccess {
  role_ids: number[]
  personal: { permission_codes: string[]; scopes: RawScope[] }
  effective: { permissions: string[]; scopes: RawScope[] }
}
export interface RawAccessBody {
  role_ids: number[]
  personal: { permission_codes: string[]; scopes: RawScope[] }
}
export interface RawUserPatch {
  email?: string
  display_name?: string
  status?: string
  expires_at?: string | null
  role_ids?: number[]
}
export interface RawDeleteUserResult {
  status: 'deleted'
  user_id: number
  removed: {
    sessions: number
    tokens: number
    layouts: number
    role_assignments: number
    dashboards: number
    dashboards_shared: number
    dashboard_shares: number
    personal_access: { roles: number; permissions: number; scopes: number }
  }
}
export interface RawInvitationBody {
  email: string
  display_name: string
  /** Role NAMES, not ids. */
  roles: string[]
  /** Future, ISO with timezone. */
  expires_at?: string
}
/** `invite_url` is a SECRET: it is declared here only to document the response and is dropped by the normalizer. */
export interface RawInvitationResult {
  user_id: number
  status: string
  invite_url?: string
  expires_at: string | null
  email_status: string
}
export interface RawAuditEntry {
  audit_id: number
  occurred_at: string
  actor_user_id: number | null
  actor_email: string | null
  action: string
  target_type: string | null
  /** A string (an endpoint path or an id as text) or null; the OpenAPI schema has no number. */
  target_id: string | null
  /** Open object; keys vary by action (sample: method, reason, permission). null when the action has no detail. */
  detail: Record<string, unknown> | null
  source_ip: string | null
}
export interface RawAuditList {
  items: RawAuditEntry[]
  total: number
  limit: number
  offset: number
  next_offset: number | null
}
