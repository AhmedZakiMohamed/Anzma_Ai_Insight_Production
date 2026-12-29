// Checks of the pure team-form helpers (validation, request bodies, role question): npm run check:teams
// NOT covered: React rendering and the real server.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import type { Team } from '../src/api/models/teams.ts'
import { createBody, draftOf, dropFromSchedule, emptyDraft, losingRole, patchBody, setSlot, validateDraft } from '../src/features/teams/teamLogic.ts'

const ann = { user_id: 1, name: 'Ann', email: 'ann@example.test' }
const bob = { user_id: 2, name: 'Bob', email: 'bob@example.test' }
const team: Team = {
  team_id: 5, name: 'HVAC', helps_with: 'Cooling', role_id: 3, role_name: 'Technical', members: [ann, bob],
  leader_user_id: 1, manager_user_id: null, on_duty_user_id: 2, leader: ann, manager: null,
  urgent_hours: 4, normal_hours: 24, low_hours: 72, is_default: false, notes: '',
  rules: [{ building_code: 'B1', system_type_code: null, min_severity: 'warning', when: 'always' }], warnings: [],
  escalate_after_hours: 0, schedule: [],
}

test('an empty form asks for name, role and the three times', () => {
  assert.deepEqual(Object.keys(validateDraft(emptyDraft())).sort(), ['low', 'name', 'normal', 'role', 'urgent'])
})
test('time allowed is a whole number from 1 to 8760', () => {
  for (const bad of ['', '0', '1.5', '-2', '8761', 'x']) assert.equal(validateDraft({ ...draftOf(team), urgent: bad }).urgent, 'hours', bad)
  assert.deepEqual(validateDraft({ ...draftOf(team), urgent: '8760' }), {})
})
test('text limits match the server and a building/system pair appears once', () => {
  const d = draftOf(team)
  const e = validateDraft({ ...d, name: 'x'.repeat(101), helpsWith: 'x'.repeat(501), notes: 'x'.repeat(2001), rules: [...d.rules, { ...d.rules[0], min_severity: 'info' }] })
  assert.deepEqual(Object.keys(e).sort(), ['helpsWith', 'name', 'notes', 'rules'])
})
test('create body carries ids and numbers, trimmed', () => {
  assert.deepEqual(createBody({ ...draftOf(team), name: '  HVAC ' }), {
    name: 'HVAC', helps_with: 'Cooling', role_id: 3, members: [1, 2], leader_user_id: 1, manager_user_id: null, on_duty_user_id: 2,
    rules: team.rules, schedule: [], escalate_after_hours: 0, urgent_hours: 4, normal_hours: 24, low_hours: 72, is_default: false, notes: '',
  })
})
test('patch sends only what changed; an untouched form sends nothing', () => {
  assert.deepEqual(patchBody({ ...draftOf(team), members: [bob, ann] }, team), {})
  assert.deepEqual(patchBody({ ...draftOf(team), urgent: '2', manager: bob }, team), { urgent_hours: 2, manager_user_id: 2 })
  assert.deepEqual(patchBody({ ...draftOf(team), leader: null }, team), { leader_user_id: null })
})
// The form passes the team its draft came from, so a later change by someone else is not sent back as this user's edit.
test('patch against the origin team carries only this user\'s edits, not another admin\'s later change', () => {
  const draft = { ...draftOf(team), notes: 'mine' }
  const refetched: Team = { ...team, name: 'Renamed elsewhere', urgent_hours: 1 }
  assert.deepEqual(patchBody(draft, team), { notes: 'mine' })
  assert.deepEqual(Object.keys(patchBody(draft, refetched)).sort(), ['name', 'notes', 'urgent_hours'])
})
test('the role question names removed members, or everyone when the role changes', () => {
  assert.deepEqual(losingRole(draftOf(team), team), [])
  assert.deepEqual(losingRole({ ...draftOf(team), members: [ann] }, team), [bob])
  assert.deepEqual(losingRole({ ...draftOf(team), roleId: 9 }, team), [ann, bob])
})
test('a schedule slot is set and cleared, and a removed member leaves it', () => {
  const s = setSlot(setSlot([], 2, 'working_user_id', 2), 1, 'outside_user_id', 1)
  assert.deepEqual(s.map((x) => x.weekday), [1, 2])
  assert.deepEqual(dropFromSchedule(s, 2), [{ weekday: 1, working_user_id: null, outside_user_id: 1 }])
  assert.equal(validateDraft({ ...draftOf(team), escalate: '-1' }).escalate, 'hours')
})
