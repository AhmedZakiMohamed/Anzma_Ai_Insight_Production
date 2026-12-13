import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { isMock } from '@/mocks/mode'
import { mockCreateRole, mockDeleteRole, mockRoles, mockScopeOptions, mockUpdateRole } from '@/mocks/admin'
import { t } from '@/lib/i18n'
import type { RawRole, RawRolesList, RawScope, RawScopeOptions } from '../models/admin'
import { adminErrorMessage } from '../adminErrors'
import { request } from '../client'
import type { ApiError } from '../errors'
import { keys } from '../keys'
import { fromScope, normalizePermission, normalizeRole, normalizeScopeOptions, type Role, type Scope } from '../normalize'

/** GET /admin/roles (roles.manage). The response carries the permission catalogue, so there is no second request. */
export function useRoles() {
  const mock = isMock('roles')
  return useQuery({
    queryKey: [...keys.admin.roles, mock ? 'mock' : 'real'],
    queryFn: async () => {
      const res = mock ? await mockRoles() : await request<RawRolesList>('/admin/roles')
      return { roles: res.items.map(normalizeRole), catalogue: res.permission_catalogue.map(normalizePermission) }
    },
  })
}

/** GET /admin/scope-options: buildings and systems the actor may grant (already limited to their own scope). */
export function useScopeOptions() {
  const mock = isMock('roles')
  return useQuery({
    queryKey: [...keys.admin.scopeOptions, mock ? 'mock' : 'real'],
    queryFn: async () => normalizeScopeOptions(mock ? await mockScopeOptions() : await request<RawScopeOptions>('/admin/scope-options')),
    staleTime: 5 * 60_000,
  })
}

/** `failed` may return a custom message for an error (or null for the standard admin copy); `refresh` also refetches admin data after such an error. */
function useAdminMutation<V, R>(fn: (v: V) => Promise<R>, done: (v: V, r: R) => string, failed?: (e: ApiError) => { message: string; refresh?: boolean; warn?: boolean } | null) {
  const qc = useQueryClient()
  return useMutation<R, ApiError, V>({
    mutationFn: fn,
    onSuccess: async (r, v) => {
      toast.success(done(v, r))
      await qc.invalidateQueries({ queryKey: keys.admin.all })
    },
    onError: async (e) => {
      const custom = failed?.(e)
      if (!custom) return void toast.error(adminErrorMessage(e))
      toast[custom.warn ? 'warning' : 'error'](custom.message)
      if (custom.refresh) await qc.invalidateQueries({ queryKey: keys.admin.all })
    },
  })
}
export { useAdminMutation }

/** POST /admin/roles: creates an EMPTY non-system role. */
export function useCreateRole() {
  return useAdminMutation(
    async (v: { name: string; description?: string }): Promise<Role> =>
      normalizeRole(isMock('roles') ? await mockCreateRole(v) : await request<RawRole>('/admin/roles', { method: 'POST', body: v })),
    (v) => `${t('admin.done.createRole')}: ${v.name}`,
  )
}

export interface RolePatch { name?: string; description?: string | null; permissionCodes?: string[]; scopes?: Scope[] }

/** PATCH /admin/roles/{id}. System roles: only permissions are editable. */
export function useUpdateRole() {
  return useAdminMutation(
    async ({ id, patch }: { id: number; patch: RolePatch; label: string }): Promise<Role> => {
      const body: { name?: string; description?: string | null; permission_codes?: string[]; scopes?: RawScope[] } = {
        name: patch.name, description: patch.description, permission_codes: patch.permissionCodes, scopes: patch.scopes?.map(fromScope),
      }
      return normalizeRole(isMock('roles') ? await mockUpdateRole(id, body) : await request<RawRole>(`/admin/roles/${id}`, { method: 'PATCH', body }))
    },
    (v) => `${t('admin.done.saveRole')}: ${v.label}`,
  )
}

/** DELETE /admin/roles/{id}: only unassigned, non-system roles. */
export function useDeleteRole() {
  return useAdminMutation(
    async ({ id }: { id: number; label: string }) => {
      if (isMock('roles')) await mockDeleteRole(id)
      else await request<void>(`/admin/roles/${id}`, { method: 'DELETE' })
    },
    (v) => `${t('admin.done.deleteRole')}: ${v.label}`,
  )
}
