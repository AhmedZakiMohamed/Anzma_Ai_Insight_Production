import { keepPreviousData, useQueries, useQuery } from '@tanstack/react-query'
import { isMock } from '@/mocks/mode'
import {
  mockDeleteUser, mockInvitationAction, mockInvite, mockPatchUser, mockPutAccess, mockSetUserStatus, mockUser, mockUserAccess, mockUsers,
} from '@/mocks/admin'
import { t } from '@/lib/i18n'
import type {
  RawAccessBody, RawDeleteUserResult, RawInvitationBody, RawInvitationResult, RawUser, RawUserAccess, RawUserPatch, RawUsersList,
} from '../models/admin'
import { isEmailNotSent } from '../adminErrors'
import { request } from '../client'
import { keys } from '../keys'
import {
  accessToBody, normalizeAdminUser, normalizeInvitation, normalizeUserAccess, userFiltersToQuery, USER_STATUSES,
  type Scope, type UserFilters, type UserStatus,
} from '../normalize'
import { useAdminMutation } from './useRoles'

const marker = (mock: boolean) => (mock ? 'mock' : 'real')

/** GET /admin/users (users.manage), real by default (mocks/mode.ts). Server paging, `q` and `status` are server filters. */
export function useAdminUsers(filters: UserFilters) {
  const mock = isMock('users')
  return useQuery({
    queryKey: [...keys.admin.users(filters), marker(mock)],
    queryFn: async () => {
      const res = mock ? await mockUsers(filters) : await request<RawUsersList>('/admin/users', { query: userFiltersToQuery(filters) })
      return { items: res.items.map(normalizeAdminUser), total: res.total, nextOffset: res.next_offset }
    },
    placeholderData: keepPreviousData,
  })
}

/** Status chip counts: one limit=1 request per status (only `total` is read). Undefined until loaded. */
export function useUserStatusCounts(q: string) {
  const mock = isMock('users')
  // A failing count only leaves that chip without a number: useQueries never throws, and the list has its own query.
  const results = useQueries({
    queries: USER_STATUSES.map((status) => ({
      queryKey: [...keys.admin.userCount(q, status), marker(mock)],
      queryFn: async () => {
        const f: UserFilters = { q, status, limit: 1, offset: 0 }
        const res = mock ? await mockUsers(f) : await request<RawUsersList>('/admin/users', { query: userFiltersToQuery(f) })
        return res.total
      },
      placeholderData: keepPreviousData,
    })),
  })
  return Object.fromEntries(USER_STATUSES.map((s, i) => [s, results[i].data])) as Record<UserStatus, number | undefined>
}

/** GET /admin/users/{id}. */
export function useAdminUser(id: number | undefined) {
  const mock = isMock('users')
  return useQuery({
    queryKey: [...keys.admin.user(id ?? -1), marker(mock)],
    queryFn: async () => normalizeAdminUser(mock ? await mockUser(id!) : await request<RawUser>(`/admin/users/${id}`)),
    enabled: id !== undefined,
  })
}

/** GET /admin/users/{id}/access. */
export function useUserAccess(id: number | undefined) {
  const mock = isMock('users')
  return useQuery({
    queryKey: [...keys.admin.access(id ?? -1), marker(mock)],
    queryFn: async () => normalizeUserAccess(mock ? await mockUserAccess(id!) : await request<RawUserAccess>(`/admin/users/${id}/access`)),
    enabled: id !== undefined,
  })
}

/** PUT /admin/users/{id}/access: replaces the whole set (roles, personal permissions, personal scopes). */
export function useSaveAccess() {
  return useAdminMutation(
    async (v: { id: number; label: string; roleIds: number[]; permissionCodes: string[]; scopes: Scope[] }) => {
      const body: RawAccessBody = accessToBody(v)
      return normalizeUserAccess(isMock('users') ? await mockPutAccess(v.id, body) : await request<RawUserAccess>(`/admin/users/${v.id}/access`, { method: 'PUT', body }))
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
      return normalizeAdminUser(isMock('users') ? await mockPatchUser(v.id, body) : await request<RawUser>(`/admin/users/${v.id}`, { method: 'PATCH', body }))
    },
    (v) => `${t('admin.done.saveProfile')}: ${v.label}`,
  )
}

/** POST /admin/users/{id}/disable | /enable. No body, idempotent. */
export function useUserStatus() {
  return useAdminMutation(
    async (v: { id: number; label: string; to: 'disable' | 'enable' }) =>
      normalizeAdminUser(isMock('users') ? await mockSetUserStatus(v.id, v.to) : await request<RawUser>(`/admin/users/${v.id}/${v.to}`, { method: 'POST' })),
    (v) => `${t(v.to === 'disable' ? 'admin.done.disable' : 'admin.done.enable')}: ${v.label}`,
  )
}

/** DELETE /admin/users/{id} with { confirm_email }. Permanent; audit history is kept. */
export function useDeleteUser() {
  return useAdminMutation(
    async (v: { id: number; label: string; confirmEmail: string }) =>
      isMock('users')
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
      return normalizeInvitation(isMock('users') ? await mockInvite(body) : await request<RawInvitationResult>('/admin/users/invitations', { method: 'POST', body }))
    },
    (v, r) => (r.emailSent ? `${t('admin.done.invite')}: ${v.email}` : `${t('admin.done.inviteNoMail')}: ${v.email}`),
    // 503: the pending user exists, only the email failed. Say so plainly and refresh the list (the user is in it now).
    (e) => (isEmailNotSent(e) ? { message: t('users.invite.emailFail.toast'), refresh: true, warn: true } : null),
  )
}

export type InvitationKind = 'resend' | 'revoke' | 'reset'
const INVITATION_PATH = { resend: ['POST', 'invitation/resend'], revoke: ['DELETE', 'invitation'], reset: ['POST', 'password-reset'] } as const

/** POST invitation/resend, DELETE invitation, POST password-reset. Links in responses are never read. */
export function useInvitationAction() {
  return useAdminMutation(
    async (v: { id: number; label: string; kind: InvitationKind }) => {
      if (isMock('users')) return mockInvitationAction(v.id, v.kind)
      const [method, path] = INVITATION_PATH[v.kind]
      await request<unknown>(`/admin/users/${v.id}/${path}`, { method })
    },
    (v) => `${t(`admin.done.${v.kind}`)}: ${v.label}`,
    (e) => (isEmailNotSent(e) ? { message: t('users.email.notSent') } : null),
  )
}
