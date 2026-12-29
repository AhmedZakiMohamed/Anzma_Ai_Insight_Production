// Pure helpers of the team form. Limits mirror app/boxes/tickets/impl/teams.py; the server stays the authority.
import type { Team, TeamBody, TeamPatch, TeamPerson, TeamRule, TeamSlot } from '../../api/models/teams.ts'

export const LIMITS = { name: 100, helpsWith: 500, notes: 2000, hours: 8760, members: 200, rules: 100 } as const

export const personName = (p: TeamPerson) => p.name?.trim() || p.email

export interface Draft {
  name: string
  helpsWith: string
  roleId: number | null
  members: TeamPerson[]
  leader: TeamPerson | null
  manager: TeamPerson | null
  onDutyId: number | null
  rules: TeamRule[]
  schedule: TeamSlot[]
  escalate: string
  urgent: string
  normal: string
  low: string
  isDefault: boolean
  notes: string
}

export const emptyDraft = (): Draft => ({
  name: '', helpsWith: '', roleId: null, members: [], leader: null, manager: null, onDutyId: null, rules: [],
  schedule: [], escalate: '0',
  urgent: '', normal: '', low: '', isDefault: false, notes: '',
})

export const draftOf = (team: Team): Draft => ({
  name: team.name, helpsWith: team.helps_with, roleId: team.role_id, members: team.members, leader: team.leader, manager: team.manager,
  onDutyId: team.on_duty_user_id, rules: team.rules, schedule: team.schedule, escalate: String(team.escalate_after_hours), urgent: String(team.urgent_hours), normal: String(team.normal_hours),
  low: String(team.low_hours), isDefault: team.is_default, notes: team.notes,
})

export type DraftError = 'required' | 'tooLong' | 'hours' | 'duplicate'
export type DraftErrors = Partial<Record<'name' | 'helpsWith' | 'role' | 'urgent' | 'normal' | 'low' | 'rules' | 'notes' | 'escalate', DraftError>>

export function validateDraft(d: Draft): DraftErrors {
  const e: DraftErrors = {}
  const name = d.name.trim()
  if (!name) e.name = 'required'
  else if (name.length > LIMITS.name) e.name = 'tooLong'
  if (d.helpsWith.length > LIMITS.helpsWith) e.helpsWith = 'tooLong'
  if (d.notes.length > LIMITS.notes) e.notes = 'tooLong'
  if (d.roleId === null) e.role = 'required'
  for (const k of ['urgent', 'normal', 'low'] as const) {
    const n = Number(d[k])
    if (!Number.isInteger(n) || n < 1 || n > LIMITS.hours) e[k] = 'hours'
  }
  const delay = Number(d.escalate)
  if (!d.escalate.trim() || !Number.isInteger(delay) || delay < 0 || delay > LIMITS.hours) e.escalate = 'hours'
  if (new Set(d.rules.map((r) => JSON.stringify([r.building_code, r.system_type_code]))).size !== d.rules.length) e.rules = 'duplicate'
  return e
}

/** Call only with a draft that passed `validateDraft`. */
export const createBody = (d: Draft): TeamBody => ({
  name: d.name.trim(), helps_with: d.helpsWith, role_id: d.roleId!, members: d.members.map((m) => m.user_id),
  leader_user_id: d.leader?.user_id ?? null, manager_user_id: d.manager?.user_id ?? null, on_duty_user_id: d.onDutyId,
  rules: d.rules, schedule: d.schedule, escalate_after_hours: Number(d.escalate), urgent_hours: Number(d.urgent), normal_hours: Number(d.normal), low_hours: Number(d.low),
  is_default: d.isDefault, notes: d.notes,
})

export const WEEKDAYS = [1, 2, 3, 4, 5, 6, 7] as const

/** Puts a person (or nobody) in one slot; a day naming nobody is left out, as the server stores it. */
export function setSlot(schedule: TeamSlot[], weekday: number, key: 'working_user_id' | 'outside_user_id', userId: number | null): TeamSlot[] {
  const day = { ...(schedule.find((s) => s.weekday === weekday) ?? { weekday, working_user_id: null, outside_user_id: null }), [key]: userId }
  const rest = schedule.filter((s) => s.weekday !== weekday)
  return (day.working_user_id === null && day.outside_user_id === null ? rest : [...rest, day]).sort((a, b) => a.weekday - b.weekday)
}

/** A removed member leaves every slot. */
export const dropFromSchedule = (schedule: TeamSlot[], userId: number) =>
  schedule.reduce((out, s) => {
    let next = out
    if (s.working_user_id === userId) next = setSlot(next, s.weekday, 'working_user_id', null)
    if (s.outside_user_id === userId) next = setSlot(next, s.weekday, 'outside_user_id', null)
    return next
  }, schedule)

/** Order of members and rules carries no meaning. */
const canonical = (v: unknown) => JSON.stringify(Array.isArray(v) ? v.map((x) => JSON.stringify(x)).sort() : v)

/** Only the changed fields, so saving a name never re-sends rules or roles the account may not be allowed to change. */
export function patchBody(d: Draft, team: Team): TeamPatch {
  const before = createBody(draftOf(team))
  const after = createBody(d)
  return Object.fromEntries(Object.entries(after).filter(([k, v]) => canonical(v) !== canonical(before[k as keyof TeamBody]))) as TeamPatch
}

/** People whose membership of the team's CURRENT role ends with this save: the ones to ask about removing it from. */
export function losingRole(d: Draft, team: Team): TeamPerson[] {
  if (d.roleId !== team.role_id) return team.members
  const kept = new Set(d.members.map((m) => m.user_id))
  return team.members.filter((m) => !kept.has(m.user_id))
}
