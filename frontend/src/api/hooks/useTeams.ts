import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { t, tf } from '@/lib/i18n'
import { mockDeleteTeam, mockPeople, mockSaveTeam, mockTeamOptions, mockTeamRoles, mockTeams } from '@/mocks/teams'
import { isMock } from '@/mocks/mode'
import { request } from '../client'
import type { ApiError } from '../errors'
import { keys } from '../keys'
import type { RawScopeOptions } from '../models/admin'
import { normalizeScopeOptions } from '../normalize'
import type { PeopleSearch, SetupStatus, Team, TeamBody, TeamList, TeamPatch, TeamRoleList } from '../models/teams'
import { useAdminMutation } from './useRoles'

/** The server's own maximum page; the screen says so when there are more. */
const PAGE = 200

/** GET /teams (teams.manage): only teams inside the caller's scope. */
export function useTeams() {
  const mock = isMock('teams')
  return useQuery({
    queryKey: [...keys.admin.teams, mock ? 'mock' : 'real'],
    queryFn: () => (mock ? mockTeams() : request<TeamList>('/teams', { query: { limit: PAGE } })),
  })
}

/** GET /teams/roles: the authority choices, without needing roles.manage. */
export function useTeamRoles() {
  const mock = isMock('teams')
  return useQuery({
    queryKey: [...keys.admin.teamRoles, mock ? 'mock' : 'real'],
    queryFn: () => (mock ? mockTeamRoles() : request<TeamRoleList>('/teams/roles')),
  })
}

/** GET /teams/options (teams.manage): buildings and systems inside the caller's scope, shaped like /admin/scope-options. */
export function useTeamOptions() {
  const mock = isMock('teams')
  return useQuery({
    queryKey: [...keys.admin.teamOptions, mock ? 'mock' : 'real'],
    queryFn: async () => normalizeScopeOptions(mock ? await mockTeamOptions() : await request<RawScopeOptions>('/teams/options')),
    staleTime: 5 * 60_000,
  })
}

/** GET /teams/people?q=: active accounts by name or email. The server needs at least 2 characters. */
export function usePeopleSearch(q: string) {
  const mock = isMock('teams')
  return useQuery({
    queryKey: [...keys.admin.people(q), mock ? 'mock' : 'real'],
    queryFn: ({ signal }) => (mock ? mockPeople(q) : request<PeopleSearch>('/teams/people', { query: { q }, signal })),
    enabled: q.length >= 2,
    placeholderData: keepPreviousData,
  })
}

// The server's refusals say what to do (scope, escalation, default team), so they are shown as sent.
const serverMessage = (e: ApiError) => (e.status === 0 ? null : { message: e.message, refresh: e.status === 404 || e.status === 409 })

export function useCreateTeam() {
  return useAdminMutation(
    (body: TeamBody) => (isMock('teams') ? mockSaveTeam(null, body) : request<Team>('/teams', { method: 'POST', body })),
    (_, team) => tf('teams.done.create', { name: team.name }),
    serverMessage,
  )
}

export function useUpdateTeam() {
  return useAdminMutation(
    ({ id, patch }: { id: number; patch: TeamPatch }) =>
      isMock('teams') ? mockSaveTeam(id, patch) : request<Team>(`/teams/${id}`, { method: 'PATCH', body: patch }),
    (_, team) => tf('teams.done.save', { name: team.name }),
    serverMessage,
  )
}

export function useDeleteTeam() {
  return useAdminMutation(
    async ({ id, removeRole }: { id: number; name: string; removeRole: boolean }) => {
      if (isMock('teams')) await mockDeleteTeam(id)
      else await request<unknown>(`/teams/${id}`, { method: 'DELETE', query: { remove_role: String(removeRole) } })
    },
    (v) => `${t('teams.done.delete')}: ${v.name}`,
    serverMessage,
  )
}

/** GET /teams/coverage (teams.manage). Keyed under the teams list, so saving a team refreshes it. */
export function useSetupStatus(enabled = true) {
  return useQuery({
    queryKey: [...keys.admin.teams, 'setup'],
    queryFn: () => request<SetupStatus>('/teams/coverage'),
    enabled,
    refetchOnMount: 'always',
  })
}
