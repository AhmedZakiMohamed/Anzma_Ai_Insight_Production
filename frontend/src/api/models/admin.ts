// DRAFT, not verified against the backend. Code-derived shapes from the backend owner (docs/draft-shapes.md, "Admin").
export interface RawPerm {
  permission_code: string
  category: string
  description: string
  is_sensitive: boolean
}
/** null on a dimension = ALL of it. An empty scopes list = NO data access. System codes are DB codes. */
export interface RawScope {
  building_code: string | null
  system_type_code: string | null
}
export interface RawRole {
  role_id: number
  name: string
  description: string | null
  is_system: boolean
  created_at: string
  permission_codes: string[]
  scopes: RawScope[]
}
export interface RawRolesList {
  items: RawRole[]
  count: number
  permission_catalogue: RawPerm[]
}
export interface RawUser {
  user_id: number
  email: string
  display_name: string
  status: string
  expires_at: string | null
  created_at: string
  last_login_at: string | null
  roles: { role_id: number; name: string }[]
  can_disable: boolean
  can_delete: boolean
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
  buildings: { building_id: number; building_code: string; name: string }[]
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
  target_type: string
  target_id: string | number
  detail: Record<string, unknown>
  source_ip: string | null
}
export interface RawAuditList {
  items: RawAuditEntry[]
  total: number
  limit: number
  offset: number
  next_offset: number | null
}
