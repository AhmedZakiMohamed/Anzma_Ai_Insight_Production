// DRAFT mock of the /teams routes (dev only, per module, see ./mode.ts). Invented values in the shape of the backend CODE, not samples.
// State is in memory. ?mock=error | slow | empty | forbidden. Scope, escalation and audit rules are NOT imitated.
import { ApiError } from '@/api/errors'
import type { PeopleSearch, Team, TeamBody, TeamList, TeamPatch, TeamPerson, TeamRoleList } from '@/api/models/teams'
import { mockRoles, mockScopeOptions } from './admin'
import { mockVariant } from './mode'

const PEOPLE: TeamPerson[] = [
  { user_id: 1, name: 'Mock Operator', email: 'operator@example.test' },
  { user_id: 2, name: 'Sample Technician', email: 'technician@example.test' },
  { user_id: 3, name: 'Sample Manager', email: 'manager@example.test' },
]

async function gate() {
  const m = mockVariant()
  await new Promise<void>((r) => setTimeout(r, m === 'slow' ? 3000 : 300))
  if (m === 'error') throw new ApiError(500, 'MOCK_ERROR', 'Mock error: the teams request failed.')
  if (m === 'forbidden') throw new ApiError(403, 'AUTH_FORBIDDEN', 'This account does not have permission for this action.')
}

let teams: Team[] = []
let nextId = 1
const person = (id: number | null) => PEOPLE.find((p) => p.user_id === id) ?? null

export async function mockTeams(): Promise<TeamList> {
  await gate()
  return { total: teams.length, limit: 200, offset: 0, items: mockVariant() === 'empty' ? [] : teams }
}

export async function mockTeamRoles(): Promise<TeamRoleList> {
  await gate()
  return { items: (await mockRoles()).items.map((r) => ({ role_id: r.role_id, name: r.name })) }
}

export async function mockTeamOptions() {
  await gate()
  return mockScopeOptions()
}

export async function mockPeople(q: string): Promise<PeopleSearch> {
  await gate()
  const s = q.toLowerCase()
  return { items: PEOPLE.filter((p) => `${p.name} ${p.email}`.toLowerCase().includes(s)) }
}

export async function mockSaveTeam(id: number | null, patch: TeamPatch | TeamBody): Promise<Team> {
  await gate()
  const old = teams.find((t) => t.team_id === id)
  const { members, remove_role: _, ...rest } = patch as TeamPatch
  const merged = { members: [], rules: [], schedule: [], escalate_after_hours: 0, ...old, ...rest } as Team
  if (members) merged.members = members.flatMap((m) => person(m) ?? [])
  const role = (await mockRoles()).items.find((r) => r.role_id === merged.role_id)
  const can = (code: string) => !!role?.permission_codes.includes(code)
  const team: Team = {
    ...merged,
    team_id: old?.team_id ?? nextId++,
    role_name: role?.name ?? '',
    is_default: merged.is_default || !teams.some((t) => t.is_default),
    leader: person(merged.leader_user_id),
    manager: person(merged.manager_user_id),
    warnings: [
      ...(can('incidents.view') ? [] : [{ code: 'ROLE_CANNOT_SEE_INCIDENTS', message: "The team's role cannot see all the incidents this team receives." }]),
      ...(can('incidents.resolve') ? [] : [{ code: 'ROLE_CANNOT_RESOLVE_INCIDENTS', message: "The team's role cannot resolve incidents." }]),
    ],
  }
  const others = teams.filter((t) => t.team_id !== team.team_id).map((t) => (team.is_default ? { ...t, is_default: false } : t))
  teams = [...others, team].sort((a, b) => a.name.localeCompare(b.name))
  return team
}

export async function mockDeleteTeam(id: number): Promise<void> {
  await gate()
  teams = teams.filter((t) => t.team_id !== id)
}
