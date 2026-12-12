import { keepPreviousData, useQueries, useQuery } from '@tanstack/react-query'
import { USE_MOCKS } from '@/mocks'
import {
  mockDeleteUser, mockInvitationAction, mockInvite, mockPatchUser, mockPutAccess, mockSetUserStatus, mockUser, mockUserAccess, mockUsers,
} from '@/mocks/admin'
import { t } from '@/lib/i18n'
import type {
  RawAccessBody, RawDeleteUserResult, RawInvitationBody, RawInvitationResult, RawUser, RawUserAccess, RawUserPatch, RawUsersList,
} from '../models/admin'
import { request } from '../client'
import { keys } from '../keys'
import {
  accessToBody, normalizeAdminUser, normalizeInvitation, normalizeUserAccess, userFiltersToQuery, USER_STATUSES,
  type Scope, type UserFilters, type UserStatus,
} from '../normalize'
import { useAdminMutation } from './useRoles'

/** GET /admin/users (users.manage). DRAFT shape. Server paging, `q` and `status` are server filters. */
export function useAdminUsers(filters: UserFilters) {
  return useQuery({
    queryKey: keys.admin.users(filters),
    queryFn: async () => {
      const res = USE_MOCKS ? await mockUsers(filters) : await request<RawUsersList>('/admin/users', { query: userFiltersToQuery(filters) })
      return { items: res.items.map(normalizeAdminUser), total: res.total, nextOffset: res.next_offset }
    },
    placeholderData: keepPreviousData,
  })
}

/** Status chip counts: one limit=1 request per status (only `total` is read). Undefined until loaded. */
export function useUserStatusCounts(q: string) {
  const results = useQueries({
    queries: USER_STATUSES.map((status) => ({
      queryKey: keys.admin.userCount(q, status),
      queryFn: async () => {
        const f: UserFilters = { q, status, limit: 1, offset: 0 }
        const res = USE_MOCKS ? await mockUsers(f) : await request<RawUsersList>('/admin/users', { query: userFiltersToQuery(f) })
        return res.total
      },
      placeholderData: keepPreviousData,
    })),
  })
  return Object.fromEntries(USER_STATUSES.map((s, i) => [s, results[i].data])) as Record<UserStatus, number | undefined>
}

/** GET /admin/users/{id}. */
export function useAdminUser(id: number | undefined) {
  return useQuery({
    queryKey: keys.admin.user(id ?? -1),
    queryFn: async () => normalizeAdminUser(USE_MOCKS ? await mockUser(id!) : await request<RawUser>(`/admin/users/${id}`)),
    enabled: id !== undefined,
  })
}

/** GET /admin/users/{id}/access. */
export function useUserAccess(id: number | undefined) {
  return useQuery({
    queryKey: keys.admin.access(id ?? -1),
    queryFn: async () => normalizeUserAccess(USE_MOCKS ? await mockUserAccess(id!) : await request<RawUserAccess>(`/admin/users/${id}/access`)),
    enabled: id !== undefined,
  })
}

/** PUT /admin/users/{id}/access: replaces the whole set (roles, personal permissions, personal scopes). */
export function useSaveAccess() {
  return useAdminMutation(
    async (v: { id: number; label: string; roleIds: number[]; permissionCodes: string[]; scopes: Scope[] }) => {
      const body: RawAccessBody = accessToBody(v)
      return normalizeUserAccess(USE_MOCKS ? await mockPutAccess(v.id, body) : await request<RawUserAccess>(`/admin/users/${v.id}/access`, { method: 'PUT', body }))
    },
    (v) => `${t('admin.done.saveAccess')}: ${v.label}`,
  )
}

export interface UserProfilePatch { email?: string; displayName?: string; expiresAt?: string }

/** PATCH /admin/users/{id}: profile fields only (access goes through PUT access, status through disable/enable). */
export function usePatchUser() {
  return useAdminMutation(
    async (v: { id: number; label: string; patch: UserProfilePatch }) => {
      const body: RawUserPatch = { email: v.patch.email, display_name: v.patch.displayName, expires_at: v.patch.expiresAt }
      return normalizeAdminUser(USE_MOCKS ? await mockPatchUser(v.id, body) : await request<RawUser>(`/admin/users/${v.id}`, { method: 'PATCH', body }))
    },
    (v) => `${t('admin.done.saveProfile')}: ${v.label}`,
  )
}

/** POST /admin/users/{id}/disable | /enable. No body, idempotent. */
export function useUserStatus() {
  return useAdminMutation(
    async (v: { id: number; label: string; to: 'disable' | 'enable' }) =>
      normalizeAdminUser(USE_MOCKS ? await mockSetUserStatus(v.id, v.to) : await request<RawUser>(`/admin/users/${v.id}/${v.to}`, { method: 'POST' })),
    (v) => `${t(v.to === 'disable' ? 'admin.done.disable' : 'admin.done.enable')}: ${v.label}`,
  )
}

/** DELETE /admin/users/{id} with { confirm_email }. Permanent; audit history is kept. */
export function useDeleteUser() {
  return useAdminMutation(
    async (v: { id: number; label: string; confirmEmail: string }) =>
      USE_MOCKS
        ? await mockDeleteUser(v.id, v.confirmEmail)
        : await request<RawDeleteUserResult>(`/admin/users/${v.id}`, { method: 'DELETE', body: { confirm_email: v.confirmEmail } }),
    (v) => `${t('admin.done.deleteUser')}: ${v.label}`,
  )
}

/**
 * POST /admin/users/invitations. The response contains the invite link, a SECRET: normalizeInvitation drops it and nothing here logs it.
 * A 503 means the user and token exist but the email failed; the caller handles that case.
 */
export function useInvite() {
  return useAdminMutation(
    async (v: { email: string; displayName: string; roleNames: string[]; expiresAt?: string }) => {
      const body: RawInvitationBody = { email: v.email, display_name: v.displayName, roles: v.roleNames, ...(v.expiresAt ? { expires_at: v.expiresAt } : {}) }
      return normalizeInvitation(USE_MOCKS ? await mockInvite(body) : await request<RawInvitationResult>('/admin/users/invitations', { method: 'POST', body }))
    },
    (v, r) => (r.emailSent ? `${t('admin.done.invite')}: ${v.email}` : `${t('admin.done.inviteNoMail')}: ${v.email}`),
  )
}

export type InvitationKind = 'resend' | 'revoke' | 'reset'
const INVITATION_PATH = { resend: ['POST', 'invitation/resend'], revoke: ['DELETE', 'invitation'], reset: ['POST', 'password-reset'] } as const

/** POST invitation/resend, DELETE invitation, POST password-reset. Links in responses are never read. */
export function useInvitationAction() {
  return useAdminMutation(
    async (v: { id: number; label: string; kind: InvitationKind }) => {
      if (USE_MOCKS) return mockInvitationAction(v.id, v.kind)
      const [method, path] = INVITATION_PATH[v.kind]
      await request<unknown>(`/admin/users/${v.id}/${path}`, { method })
    },
    (v) => `${t(`admin.done.${v.kind}`)}: ${v.label}`,
  )
}
