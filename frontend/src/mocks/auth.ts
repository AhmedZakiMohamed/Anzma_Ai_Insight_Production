// Mock session for VITE_USE_MOCKS=true. Shape is the real GET /auth/me (sample-verified): `?mock=restricted` drops roles.manage, dashboard.customize and users.manage.
// Sign out and sign in still work: a sessionStorage flag decides whether the mock session exists.
import type { AuthMeUser } from '@/api/models/auth_me'

const SIGNED_OUT = 'anzma_mock_signed_out'
const latency = () => new Promise<void>((r) => setTimeout(r, 150))

const ALL_PERMISSIONS = [
  'alerts.explain', 'alerts.run_detection', 'alerts.view', 'analytics.run', 'audit.view', 'chat.use', 'connectors.test', 'dashboard.customize',
  'dashboard.view', 'equipment.view', 'incidents.ack', 'incidents.resolve', 'incidents.view', 'roles.manage', 'sources.manage', 'sources.view', 'users.manage',
]
const RESTRICTED_OUT = ['roles.manage', 'dashboard.customize', 'users.manage']
const ADMIN_SCOPES = [{ building_id: null, building_code: null, system_type_code: null }]

const MOCK_USER: AuthMeUser = {
  kind: 'user', user_id: 1, email: 'operator@example.test', display_name: 'Mock Operator',
  user: { user_id: 1, email: 'operator@example.test', display_name: 'Mock Operator' },
  roles: ['Administrator'],
  effective: { permissions: ALL_PERMISSIONS, scopes: ADMIN_SCOPES },
}
const RESTRICTED_USER: AuthMeUser = {
  ...MOCK_USER,
  roles: ['Operator'],
  effective: { permissions: ALL_PERMISSIONS.filter((p) => !RESTRICTED_OUT.includes(p)), scopes: ADMIN_SCOPES },
}

const MODULES_KEY = 'anzma_mock_modules'

/** Dev override: `?mock_modules=alerts,chat` (remembered for the session); `?mock_modules=` clears it. null = no override. */
export function getMockModules(): string[] | null {
  const q = new URLSearchParams(window.location.search)
  if (q.has('mock_modules')) {
    const v = (q.get('mock_modules') ?? '').trim()
    if (v) sessionStorage.setItem(MODULES_KEY, v)
    else sessionStorage.removeItem(MODULES_KEY)
  }
  const stored = sessionStorage.getItem(MODULES_KEY)
  return stored === null ? null : stored.split(',').map((m) => m.trim()).filter(Boolean)
}

/** Same contract as the real hook: the user, or null when not signed in. */
export async function mockMe(): Promise<AuthMeUser | null> {
  await latency()
  if (sessionStorage.getItem(SIGNED_OUT)) return null
  const modules = getMockModules()
  const variant = new URLSearchParams(window.location.search).get('mock')
  const base = variant === 'restricted' ? RESTRICTED_USER : MOCK_USER
  const user = variant === 'managed' ? { ...base, auth_provider: 'oidc' } : base
  return modules ? { ...user, enabledModules: modules } : user
}

export async function mockLogin(): Promise<void> {
  await latency()
  sessionStorage.removeItem(SIGNED_OUT)
}

export async function mockLogout(): Promise<void> {
  sessionStorage.setItem(SIGNED_OUT, '1')
}
