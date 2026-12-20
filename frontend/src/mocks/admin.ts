// DRAFT, not verified against the backend. Every shape below comes from backend CODE read by the backend owner, not from samples
// (docs/draft-shapes.md, "Admin (code-derived, not sample-verified)"). Fixtures are invented values for that shape.
// State is in memory: reloading the page resets it. The mock actor is user 1 (mocks/auth.ts).
// URL switch (remembered for the session; `?mock=` clears it; per-module switch: mocks/mode.ts): ?mock=error | slow | empty | forbidden | many | readonly | escalate | emailfail
//   forbidden  every request 403 (ForbiddenState)      readonly  reads work, every change fails with 403 (actions disabled)
//   escalate   granting roles.manage / users.manage fails with 403 PERMISSION_ESCALATION; an all-data scope fails with 403 ROLE_SCOPE_ESCALATION
//   emailfail  inviting creates the pending user, then answers 503 (email not sent)
//   many       adds 120 generated users and 300 audit rows to test paging
import { ApiError } from '@/api/errors'
import type {
  RawAccessBody, RawAuditEntry, RawAuditList, RawDeleteUserResult, RawInvitationBody, RawInvitationResult, RawPerm, RawRole, RawRolesList,
  RawScope, RawScopeOptions, RawUser, RawUserAccess, RawUserPatch, RawUsersList,
} from '@/api/models/admin'
import type { AuditFilters, UserFilters } from '@/api/normalize'
import filtersJson from './dashboard_filters.json'
import { mockVariant } from './mode'

const ME = 1
const delay = (ms: number) => new Promise<void>((r) => setTimeout(r, ms))
const mode = () => mockVariant()
const MIN = 60_000
const iso = (msAgo: number) => new Date(Date.now() - msAgo).toISOString()

async function gate(write = false) {
  const m = mode()
  await delay(m === 'slow' ? 3000 : 300)
  if (m === 'error' && !write) throw new ApiError(500, 'MOCK_ERROR', 'Mock error: the administration request failed.')
  if (m === 'forbidden' || (m === 'readonly' && write)) throw new ApiError(403, 'AUTH_FORBIDDEN', 'Missing permission for this administration action.')
}
const fail = (status: number, code: string, message: string): never => { throw new ApiError(status, code, message) }

// ---- Permission catalogue: the fixed 17 codes ----
const P = (permission_code: string, category: string, description: string, is_sensitive = false): RawPerm =>
  ({ permission_code, category, description, is_sensitive })
const CATALOGUE: RawPerm[] = [
  P('alerts.view', 'alerts', 'View alerts and their evidence'),
  P('alerts.explain', 'alerts', 'Request AI explanations for alerts'),
  P('alerts.run_detection', 'alerts', 'Trigger alert detection runs manually'),
  P('analytics.run', 'analytics', 'Run analytics tools (for example doors after hours, offline frequency)'),
  P('audit.view', 'administration', 'View the audit log', true),
  P('roles.manage', 'administration', 'Create and edit roles, their permissions and scopes', true),
  P('users.manage', 'administration', 'Create, activate and disable users and assign roles', true),
  P('chat.use', 'chat', 'Use the AI chat assistant'),
  P('connectors.test', 'sources', 'Test a source connection'),
  P('sources.view', 'sources', 'See data sources and their status'),
  P('sources.manage', 'sources', 'Change data sources', true),
  P('dashboard.view', 'dashboard', 'View the dashboard overview, trends and equipment health'),
  P('dashboard.customize', 'dashboard', 'Customize own dashboard layout and filters'),
  P('dashboard.share', 'dashboard', 'Share own dashboards with users and roles (view or edit)'),
  P('equipment.view', 'equipment', 'See equipment health'),
  P('incidents.view', 'incidents', 'See incidents'),
  P('incidents.ack', 'incidents', 'Acknowledge incidents'),
  P('incidents.resolve', 'incidents', 'Resolve incidents'),
]
const ALL_CODES = CATALOGUE.map((p) => p.permission_code)
const VIEW_CODES = ['alerts.view', 'dashboard.view', 'equipment.view', 'incidents.view', 'sources.view']
const ALL_DATA: RawScope[] = [{ building_code: null, system_type_code: null }]

// ---- Roles ----
let roles: RawRole[] = [
  { role_id: 1, name: 'Administrator', description: 'Full access to data and administration.', is_system: true, created_at: iso(90 * 86400_000), permission_codes: ALL_CODES, scopes: ALL_DATA },
  { role_id: 2, name: 'Operator', description: 'Works alerts and incidents.', is_system: true, created_at: iso(90 * 86400_000),
    permission_codes: [...VIEW_CODES, 'alerts.explain', 'chat.use', 'analytics.run', 'dashboard.customize', 'incidents.ack', 'incidents.resolve'], scopes: ALL_DATA },
  { role_id: 3, name: 'Viewer', description: 'Read-only access.', is_system: true, created_at: iso(90 * 86400_000), permission_codes: VIEW_CODES, scopes: ALL_DATA },
  { role_id: 4, name: 'HVAC technician', description: 'Acknowledges incidents on HVAC equipment in the main tower.', is_system: false, created_at: iso(21 * 86400_000),
    permission_codes: [...VIEW_CODES, 'incidents.ack'], scopes: [{ building_code: 'MAIN-TOWER', system_type_code: 'HVAC' }] },
  { role_id: 5, name: 'Network on-call', description: null, is_system: false, created_at: iso(9 * 86400_000),
    permission_codes: [...VIEW_CODES, 'incidents.ack', 'incidents.resolve'],
    scopes: [{ building_code: null, system_type_code: 'NETWORKING' }, { building_code: 'DATA-CENTER-ANNEX', system_type_code: 'ACCESS_CONTROL' }] },
  { role_id: 6, name: 'Contractor (no data)', description: 'Placeholder with no data access yet.', is_system: false, created_at: iso(2 * 86400_000), permission_codes: ['dashboard.view'], scopes: [] },
]
let nextRoleId = 7

// ---- Users ----
const U = (user_id: number, email: string, display_name: string, status: string, roleIds: number[], extra: Partial<RawUser> = {}): RawUser => ({
  user_id, email, display_name, status, expires_at: null, created_at: iso((40 - user_id) * 86400_000), last_login_at: null,
  roles: [], can_disable: true, can_delete: false, disabled_at: null, dashboards_owned: 0, dashboards_shared: 0, ...extra, ...{ _roleIds: roleIds },
} as RawUser)
type Stored = RawUser & { _roleIds?: number[] }
let users: Stored[] = [
  U(1, 'operator@example.test', 'Mock Operator', 'active', [1], { last_login_at: iso(5 * MIN) }),
  U(2, 'dana.whitfield@example.test', 'Dana Whitfield', 'active', [2], { last_login_at: iso(3 * 60 * MIN) }),
  U(3, 'omar.haddad@example.test', 'Omar Haddad', 'active', [3], { last_login_at: iso(2 * 86400_000) }),
  U(4, 'lena.kruger@example.test', 'Lena Kruger', 'active', [4, 5], { last_login_at: iso(26 * 60 * MIN) }),
  U(5, 'ines.duarte@example.test', 'Ines Duarte', 'active', [1], { last_login_at: iso(9 * 86400_000) }),
  U(6, 'priya.nair@example.test', 'Priya Nair', 'pending', [2], { expires_at: iso(-5 * 86400_000) }),
  U(7, 'tomas.rivera@example.test', 'Tomas Rivera', 'pending', [3], { expires_at: iso(2 * 86400_000) }),
  U(8, 'sam.okoye@example.test', 'Sam Okoye', 'disabled', [2], { last_login_at: iso(30 * 86400_000), disabled_at: iso(6 * 86400_000) }),
  U(9, 'hana.sato@example.test', 'Hana Sato', 'disabled', [3], { disabled_at: iso(40 * 86400_000) }),
]
const personal = new Map<number, { permission_codes: string[]; scopes: RawScope[] }>([
  [4, { permission_codes: ['analytics.run'], scopes: [] }],
  [3, { permission_codes: [], scopes: [{ building_code: 'DATA-CENTER-ANNEX', system_type_code: null }] }],
])
let nextUserId = 100

const roleById = (id: number) => roles.find((r) => r.role_id === id)
const activeAdmins = () => users.filter((u) => u.status === 'active' && u._roleIds?.includes(1))

/** Server flags, recomputed on every read like the backend does. */
function view(u: Stored): RawUser {
  const lastAdmin = u.status === 'active' && !!u._roleIds?.includes(1) && activeAdmins().length === 1
  const { _roleIds, ...rest } = u
  return {
    ...rest,
    roles: (_roleIds ?? []).flatMap((id) => { const r = roleById(id); return r ? [{ role_id: r.role_id, name: r.name }] : [] }),
    can_disable: u.status !== 'disabled' && u.user_id !== ME && !lastAdmin,
    can_delete: u.status !== 'active' && u.user_id !== ME,
  }
}
function find(id: number): Stored {
  const u = users.find((x) => x.user_id === id)
  return u ?? fail(404, 'USER_NOT_FOUND', 'User not found.')
}
function generated(): Stored[] {
  if (mode() !== 'many') return []
  const st = ['active', 'active', 'active', 'pending', 'disabled']
  return Array.from({ length: 120 }, (_, k) => U(1000 + k, `user${k + 1}@example.test`, `Generated User ${k + 1}`, st[k % 5], [3], { last_login_at: iso(k * 3 * 60 * MIN) }))
}
const allUsers = () => [...users, ...generated()]

// ---- Audit ----
let audit: RawAuditEntry[] = []
let nextAuditId = 1
function log(action: string, target_type: string, target_id: number | string, detail: Record<string, unknown>, at = Date.now(), actor = ME) {
  const a = users.find((u) => u.user_id === actor)
  audit.unshift({
    audit_id: nextAuditId++, occurred_at: new Date(at).toISOString(), actor_user_id: a ? a.user_id : null, actor_email: a ? a.email : null,
    action, target_type, target_id: String(target_id), detail, source_ip: '10.20.4.17',
  })
}
function seedAudit() {
  const now = Date.now()
  const h = (n: number) => now - n * 60 * MIN
  log('auth.invite_accepted', 'user', 3, { via: 'invitation' }, h(240), 3)
  log('user.updated', 'user', 4, { changes: { display_name: { from: 'L. Kruger', to: 'Lena Kruger' } } }, h(200))
  log('role.created', 'role', 4, { name: 'HVAC technician' }, h(190))
  log('role.updated', 'role', 4, { permission_codes: { added: ['incidents.ack'], removed: [] }, scopes: { before: [], after: [{ building_code: 'MAIN-TOWER', system_type_code: 'HVAC' }] } }, h(188))
  log('user.access_updated', 'user', 4, { role_ids: { before: [3], after: [4, 5] }, personal_permissions_added: ['analytics.run'] }, h(150))
  log('auth.invite_created', 'user', 6, { email: 'priya.nair@example.test', roles: ['Operator'] }, h(120))
  log('auth.invite_resent', 'user', 6, { email: 'priya.nair@example.test' }, h(90))
  log('auth.invite_created', 'user', 7, { email: 'tomas.rivera@example.test', roles: ['Viewer'] }, h(80))
  log('user.disabled', 'user', 8, { revoked: { sessions: 2, tokens: 0 } }, h(70))
  log('auth.password_reset_requested', 'user', 2, { channel: 'email' }, h(60), 2)
  log('auth.password_reset', 'user', 2, {}, h(55), 2)
  log('auth.password_reset_link_created', 'user', 5, { email: 'ines.duarte@example.test' }, h(40))
  log('user.enabled', 'user', 9, {}, h(35))
  log('user.disabled', 'user', 9, { revoked: { sessions: 0, tokens: 1 } }, h(30))
  log('auth.invite_revoked', 'user', 99, { email: 'former.invitee@example.test' }, h(25))
  log('user.deleted', 'user', 99, { email: 'former.invitee@example.test', removed: { sessions: 0, tokens: 0, layouts: 0, role_assignments: 1 } }, h(24))
  log('role.deleted', 'role', 99, { name: 'Trial role' }, h(20))
  log('role.updated', 'role', 5, { description: { from: null, to: 'Network on-call' } }, h(12))
  log('legacy.import_finished', 'system', 'import-7', { rows: 41, note: 'Action unknown to this screen on purpose.' }, h(8))
  log('user.access_updated', 'user', 3, { personal_scopes_added: [{ building_code: 'DATA-CENTER-ANNEX', system_type_code: null }] }, h(5))
  // The real log is mostly this action (sample-verified shape): target is an endpoint path, detail has method, reason (null) and permission.
  const access = (path: string, permission: string, mins: number) =>
    log('api.access_granted', 'api_endpoint', path, { method: 'GET', reason: null, permission }, now - mins * MIN)
  access('/admin/audit', 'audit.view', 3)
  access('/admin/users/7/access', 'users.manage', 4)
  access('/admin/roles', 'roles.manage', 4)
  audit.sort((a, b) => b.occurred_at.localeCompare(a.occurred_at))
}
seedAudit()
function manyAudit(): RawAuditEntry[] {
  if (mode() !== 'many') return []
  return Array.from({ length: 300 }, (_, k) => ({
    audit_id: 5000 + k, occurred_at: iso((k + 1) * 11 * MIN + 7 * 86400_000), actor_user_id: 2, actor_email: 'dana.whitfield@example.test',
    action: k % 3 ? 'user.updated' : 'role.updated', target_type: k % 3 ? 'user' : 'role', target_id: k % 3 ? '3' : '2', detail: { generated: k }, source_ip: '10.20.4.9',
  }))
}

const page = <T,>(rows: T[], limit: number, offset: number) => {
  const items = rows.slice(offset, offset + limit)
  return { items, total: rows.length, limit, offset, next_offset: offset + limit < rows.length ? offset + limit : null }
}

// ---- Roles API ----
export async function mockRoles(): Promise<RawRolesList> {
  await gate()
  const items = mode() === 'empty' ? [] : roles
  return { items, count: items.length, permission_catalogue: CATALOGUE }
}
function checkEscalation(codes: string[] | undefined, scopes?: RawScope[]) {
  if (mode() !== 'escalate') return
  if (codes?.some((c) => c === 'roles.manage' || c === 'users.manage'))
    fail(403, 'PERMISSION_ESCALATION', 'You can only grant permissions you hold yourself (roles.manage, users.manage).')
  if (scopes?.some((s) => s.building_code === null && s.system_type_code === null))
    fail(403, 'ROLE_SCOPE_ESCALATION', 'You can only grant data scope you hold yourself.')
}
function checkName(name: string, except?: number) {
  const n = name.trim()
  if (n.length < 1 || n.length > 100) fail(422, 'ROLE_NAME_INVALID', 'The name must be 1 to 100 characters.')
  if (roles.some((r) => r.role_id !== except && r.name.toLowerCase() === n.toLowerCase())) fail(409, 'ADMIN_CONFLICT', 'A role with this name already exists.')
}
export async function mockCreateRole(body: { name: string; description?: string }): Promise<RawRole> {
  await gate(true)
  checkName(body.name)
  const r: RawRole = { role_id: nextRoleId++, name: body.name.trim(), description: body.description?.trim() || null, is_system: false, created_at: new Date().toISOString(), permission_codes: [], scopes: [] }
  roles = [...roles, r]
  log('role.created', 'role', r.role_id, { name: r.name })
  return r
}
export async function mockUpdateRole(id: number, body: { name?: string; description?: string | null; permission_codes?: string[]; scopes?: RawScope[] }): Promise<RawRole> {
  await gate(true)
  const r = roleById(id) ?? fail(404, 'ROLE_NOT_FOUND', 'Role not found.')
  if (r.is_system && (body.name !== undefined || body.description !== undefined || body.scopes !== undefined))
    fail(409, 'SYSTEM_ROLE_PROTECTED', 'System roles keep their name, description and scopes. Only permissions can change.')
  if (Object.values(body).every((v) => v === undefined)) fail(422, 'ROLE_UPDATE_EMPTY', 'Nothing to update.')
  checkEscalation(body.permission_codes, body.scopes)
  if (body.name !== undefined) checkName(body.name, id)
  const before = r.permission_codes
  const next: RawRole = { ...r, ...(body.name !== undefined ? { name: body.name.trim() } : {}), ...(body.description !== undefined ? { description: body.description?.trim() || null } : {}),
    ...(body.permission_codes ? { permission_codes: body.permission_codes } : {}), ...(body.scopes ? { scopes: body.scopes } : {}) }
  roles = roles.map((x) => (x.role_id === id ? next : x))
  log('role.updated', 'role', id, {
    ...(body.permission_codes ? { permission_codes: { added: body.permission_codes.filter((c) => !before.includes(c)), removed: before.filter((c) => !body.permission_codes!.includes(c)) } } : {}),
    ...(body.scopes ? { scopes: { before: r.scopes, after: body.scopes } } : {}),
    ...(body.name !== undefined && body.name.trim() !== r.name ? { name: { from: r.name, to: body.name.trim() } } : {}),
  })
  return next
}
export async function mockDeleteRole(id: number): Promise<void> {
  await gate(true)
  const r = roleById(id) ?? fail(404, 'ROLE_NOT_FOUND', 'Role not found.')
  if (r.is_system) fail(409, 'SYSTEM_ROLE_PROTECTED', 'System roles cannot be deleted.')
  if (users.some((u) => u._roleIds?.includes(id))) fail(409, 'ROLE_IN_USE', 'This role is assigned to users. Remove it from them first.')
  roles = roles.filter((x) => x.role_id !== id)
  log('role.deleted', 'role', id, { name: r.name })
}

// ---- Users API ----
export async function mockUsers(f: UserFilters): Promise<RawUsersList> {
  await gate()
  const needle = f.q.toLowerCase()
  const rows = mode() === 'empty' ? [] : allUsers()
    .filter((u) => (!f.status || u.status === f.status) && (!needle || u.email.toLowerCase().includes(needle) || u.display_name.toLowerCase().includes(needle)))
  const p = page(rows, f.limit, f.offset)
  return { ...p, items: p.items.map(view) }
}
export async function mockUser(id: number): Promise<RawUser> {
  await gate()
  return view(allUsers().find((x) => x.user_id === id) ?? fail(404, 'USER_NOT_FOUND', 'User not found.'))
}
export async function mockScopeOptions(): Promise<RawScopeOptions> {
  await gate()
  const f = filtersJson as unknown as { systems: { code: string }[]; buildings: { building_id: number; building_code: string; name: string }[] }
  return { buildings: f.buildings, system_types: f.systems.map((s) => ({ code: s.code })) }
}
function effective(u: Stored): RawUserAccess['effective'] {
  const rs = (u._roleIds ?? []).flatMap((id) => roleById(id) ?? [])
  const p = personal.get(u.user_id) ?? { permission_codes: [], scopes: [] }
  const perms = [...new Set([...rs.flatMap((r) => r.permission_codes), ...p.permission_codes])]
  const seen = new Set<string>()
  const scopes = [...rs.flatMap((r) => r.scopes), ...p.scopes].filter((s) => { const k = `${s.building_code}|${s.system_type_code}`; return seen.has(k) ? false : (seen.add(k), true) })
  return { permissions: ALL_CODES.filter((c) => perms.includes(c)), scopes }
}
export async function mockUserAccess(id: number): Promise<RawUserAccess> {
  await gate()
  const u = find(id)
  return { role_ids: u._roleIds ?? [], personal: personal.get(id) ?? { permission_codes: [], scopes: [] }, effective: effective(u) }
}
export async function mockPutAccess(id: number, body: RawAccessBody): Promise<RawUserAccess> {
  await gate(true)
  const u = find(id)
  if (new Set(body.role_ids).size !== body.role_ids.length) fail(422, 'USER_ROLES_INVALID', 'Role ids must be unique.')
  if (body.role_ids.some((r) => !roleById(r))) fail(422, 'USER_ROLES_INVALID', 'One of the roles does not exist.')
  checkEscalation(body.personal.permission_codes, body.personal.scopes)
  if (id === ME && !body.role_ids.includes(1)) fail(409, 'CANNOT_MODIFY_SELF', 'You cannot remove your own administrator role.')
  if (u.status === 'active' && u._roleIds?.includes(1) && !body.role_ids.includes(1) && activeAdmins().length === 1) fail(409, 'LAST_ADMINISTRATOR', 'This is the last active administrator.')
  const before = u._roleIds ?? []
  u._roleIds = body.role_ids
  personal.set(id, body.personal)
  log('user.access_updated', 'user', id, { role_ids: { before, after: body.role_ids }, personal_permissions: body.personal.permission_codes, personal_scopes: body.personal.scopes })
  return { role_ids: u._roleIds, personal: body.personal, effective: effective(u) }
}
export async function mockPatchUser(id: number, body: RawUserPatch): Promise<RawUser> {
  await gate(true)
  const u = find(id)
  if (Object.values(body).every((v) => v === undefined)) fail(422, 'USER_UPDATE_EMPTY', 'Nothing to update.')
  if (body.email !== undefined && !body.email.includes('@')) fail(422, 'USER_EMAIL_INVALID', 'Invalid email.')
  if (body.display_name !== undefined && !body.display_name.trim()) fail(422, 'USER_DISPLAY_NAME_INVALID', 'Invalid display name.')
  if (body.status !== undefined && !['pending', 'active', 'disabled'].includes(body.status)) fail(422, 'USER_STATUS_INVALID', 'Unknown status.')
  if (body.role_ids && new Set(body.role_ids).size !== body.role_ids.length) fail(422, 'USER_ROLES_INVALID', 'Role ids must be unique.')
  const { role_ids, ...rest } = body
  Object.assign(u, rest)
  if (role_ids) u._roleIds = role_ids
  log('user.updated', 'user', id, { changes: Object.keys(body) })
  return view(u)
}
export async function mockSetUserStatus(id: number, to: 'disable' | 'enable'): Promise<RawUser> {
  await gate(true)
  const u = find(id)
  if (to === 'disable') {
    if (u.user_id === ME) fail(409, 'CANNOT_MODIFY_SELF', 'You cannot disable your own account.')
    if (u.status !== 'disabled') {
      if (!view(u).can_disable) fail(409, 'LAST_ADMINISTRATOR', 'This is the last active administrator.')
      u.status = 'disabled'
      u.disabled_at = new Date().toISOString()
      log('user.disabled', 'user', id, { revoked: { sessions: 1, tokens: 0 } })
    }
  } else if (u.status === 'disabled') {
    u.status = 'active'
    u.disabled_at = null
    log('user.enabled', 'user', id, {})
  }
  return view(u)
}
export async function mockDeleteUser(id: number, confirm_email: string): Promise<RawDeleteUserResult> {
  await gate(true)
  const u = find(id)
  if (u.user_id === ME) fail(409, 'CANNOT_MODIFY_SELF', 'You cannot delete your own account.')
  if (u.status === 'active') fail(409, 'USER_MUST_BE_DISABLED_FIRST', 'Disable the user before deleting.')
  if (confirm_email.trim().toLowerCase() !== u.email.toLowerCase()) fail(422, 'DELETE_CONFIRMATION_REQUIRED', 'The email does not match.')
  users = users.filter((x) => x.user_id !== id)
  const removed = { sessions: 0, tokens: u.status === 'pending' ? 1 : 0, layouts: 0, dashboards: 0, dashboards_shared: 0, dashboard_shares: 0, role_assignments: u._roleIds?.length ?? 0, personal_access: { roles: 1, permissions: personal.get(id)?.permission_codes.length ?? 0, scopes: personal.get(id)?.scopes.length ?? 0 } }
  log('user.deleted', 'user', id, { email: u.email, removed })
  return { status: 'deleted', user_id: id, removed }
}
export async function mockInvite(b: RawInvitationBody): Promise<RawInvitationResult> {
  await gate(true)
  if (users.some((u) => u.email.toLowerCase() === b.email.toLowerCase())) fail(409, 'ADMIN_CONFLICT', 'A user with this email already exists.')
  const ids = b.roles.map((n) => roles.find((r) => r.name === n)?.role_id)
  if (ids.some((i) => i === undefined)) fail(422, 'USER_ROLES_INVALID', 'One of the roles does not exist.')
  const id = nextUserId++
  users = [...users, U(id, b.email, b.display_name, 'pending', ids as number[], { expires_at: b.expires_at ?? null, created_at: new Date().toISOString() })]
  log('auth.invite_created', 'user', id, { email: b.email, roles: b.roles })
  if (mode() === 'emailfail') fail(503, 'EMAIL_SEND_FAILED', 'The invitation was created but the email could not be sent.') // documented 503, code not verified
  return { user_id: id, status: 'pending', invite_url: 'https://example.invalid/never-shown', expires_at: b.expires_at ?? null, email_status: 'sent' }
}
export async function mockInvitationAction(id: number, kind: 'resend' | 'revoke' | 'reset'): Promise<void> {
  await gate(true)
  const u = find(id)
  if (kind === 'reset') {
    if (u.status !== 'active') fail(422, 'USER_STATUS_INVALID', 'Reset links are only for active users.')
    log('auth.password_reset_link_created', 'user', id, { email: u.email })
    return
  }
  if (u.status !== 'pending') {
    if (kind === 'resend') fail(409, 'ACCOUNT_ALREADY_ACTIVE', 'This account is already active.')
    fail(404, 'NOT_FOUND', 'There is no invitation to revoke.') // documented (404 if none), code not verified
  }
  log(kind === 'resend' ? 'auth.invite_resent' : 'auth.invite_revoked', 'user', id, { email: u.email })
}

// ---- Audit API ----
export async function mockAudit(f: AuditFilters): Promise<RawAuditList> {
  await gate()
  if (f.after && f.before && f.after > f.before) fail(422, 'AUDIT_FILTER_INVALID', 'The start date is after the end date.')
  const after = f.after ? new Date(`${f.after}T00:00:00`).getTime() : -Infinity
  const before = f.before ? new Date(`${f.before}T23:59:59.999`).getTime() : Infinity
  const rows = mode() === 'empty' ? [] : [...audit, ...manyAudit()].filter((e) => {
    const at = new Date(e.occurred_at).getTime()
    return (!f.action || e.action === f.action) && !f.excludeAction?.includes(e.action) && (!f.actorId || e.actor_user_id === f.actorId) && (!f.targetType || e.target_type === f.targetType)
      && (!f.targetId || String(e.target_id) === f.targetId) && at >= after && at <= before
  })
  return page(rows, f.limit, f.offset)
}
