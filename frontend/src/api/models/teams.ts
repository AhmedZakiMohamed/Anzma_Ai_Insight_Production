// Written by hand from the backend code (app/api/tickets_api.py, app/boxes/tickets/impl/teams.py), NOT sample-verified and not in openapi.json yet.
export interface TeamPerson {
  user_id: number
  name: string | null
  email: string
}
export interface TeamRule {
  /** null = all buildings. */
  building_code: string | null
  /** DB system code; null = all system types. */
  system_type_code: string | null
  min_severity: 'info' | 'warning' | 'critical'
  /** By the building's working hours. */
  when: 'always' | 'working' | 'outside'
}
/** One weekday of the on-duty schedule (1 = Monday). null = the team's "on duty now". */
export interface TeamSlot {
  weekday: number
  working_user_id: number | null
  outside_user_id: number | null
}
export interface TeamWarning {
  code: string
  message: string
}
/** One item of GET /teams; POST and PATCH answer with the same shape. */
export interface Team {
  team_id: number
  name: string
  helps_with: string
  role_id: number
  role_name: string
  members: TeamPerson[]
  leader_user_id: number | null
  manager_user_id: number | null
  on_duty_user_id: number | null
  leader: TeamPerson | null
  manager: TeamPerson | null
  urgent_hours: number
  normal_hours: number
  low_hours: number
  is_default: boolean
  notes: string
  rules: TeamRule[]
  escalate_after_hours: number
  schedule: TeamSlot[]
  warnings: TeamWarning[]
}
export interface TeamList {
  total: number
  limit: number
  offset: number
  items: Team[]
}
/** GET /teams/roles (teams.manage): assignable roles, names only. */
export interface TeamRoleList {
  items: { role_id: number; name: string }[]
}
/** GET /teams/people?q= (2 to 254 characters, at most 10 results). */
export interface PeopleSearch {
  items: TeamPerson[]
}
/** POST /teams body. PATCH takes any subset of it plus remove_role. */
export interface TeamBody {
  name: string
  helps_with: string
  role_id: number
  members: number[]
  leader_user_id: number | null
  manager_user_id: number | null
  on_duty_user_id: number | null
  rules: TeamRule[]
  urgent_hours: number
  normal_hours: number
  low_hours: number
  is_default: boolean
  notes: string
  escalate_after_hours: number
  schedule: TeamSlot[]
}
export type TeamPatch = Partial<TeamBody> & { remove_role?: boolean }

/** GET /teams/coverage: what the first-time setup still needs. */
export interface SetupGap { building_code: string; system_type_code: string; team_name: string | null }
export interface SetupStatus {
  has_team: boolean
  steps: { roles: boolean; people: boolean; teams: boolean; coverage: boolean }
  gaps: SetupGap[]
}
