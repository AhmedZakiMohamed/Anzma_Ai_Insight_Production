# Tickets stage 6: no ticket for someone who cannot open it, and a first-time setup checklist

Status: **APPROVED and built, 2026-12-30.** Security review: two small points fixed; step flags stay installation-wide.
Not done: on-screen try.
Source: Amr, 2026-12-30: assignment stays automatic, roles, teams and members are set up the first time the dashboard is
opened; "Both parts, build after approval".

## Intent

An automatic ticket always reaches someone who can open and work it, and the boss sees at the start what is still missing.

## Today (read in the code, 2026-12-30)

- An incident goes to the most specific matching team rule, else the default team (`impl/assignment.py`, `pick_team`).
- The owner is the scheduled person, else on duty, else the leader (`impl/tickets.py`, `_default_owner`). Only the
  scheduled person is checked for access. Seen: a camera ticket given to an HVAC-only technician, who got 404.
- No team means no ticket.
- Saving a team warns when its role cannot see its incidents (`impl/teams.py`, `_warnings`). Nothing shows a building
  or system that no suitable team covers.

## Part 1: safety net

Owner of an automatic ticket = the first **active** person who **can open it**, in this order:
scheduled, on duty, team leader, other team members, team manager, Administrator.

- The team does not change, so the leader still sees who it was meant for, and an admin can move it.
- An Administrator who receives one should pass it on (assign or move). If the only Administrator does the work
  themself, nobody else may be able to confirm it (the solver cannot confirm).
- The history says why, for example "Nobody in Cooling can open CCTV".
- Tickets already open are not changed. Requests are already refused in this case.

## Part 2: first-time setup checklist

A **Setup** page under Administration, for people who manage teams.

| Step | Done when | Opens |
|---|---|---|
| 1. Roles | a non-administrator role can work tickets | Roles |
| 2. People | an active user has such a role | Users |
| 3. Teams | a default team exists with a leader and members | Teams |
| 4. Coverage | every building and system with equipment lands on a team with someone who can open it | Teams |

- Step 4 lists each gap, for example "DATA-CENTER-ANNEX, CCTV: goes to Cooling, nobody there can open it".
- It opens by itself after sign-in while there is no team. "Skip for now" stops that on this device.
- It stays in the menu afterwards, so a new building or system shows up as a gap.
- English and Arabic. It links to the existing screens and does not rebuild them.

## Approaches

| Question | Options | Choice |
|---|---|---|
| Nobody in the team can open it | leave it without an owner; give it to the admin; pick another team | Admin (approved in chat) |
| Remembering "setup done" | a stored flag; work it out from the data | From the data: no migration, never out of date |
| Coverage gaps | block saving a team; show them | Show them: a half-finished setup must still be saveable |

## Steps, in order

1. Safety net in `_default_owner`, with unit tests and one real-database test. No migration.
2. `GET /teams/coverage` (needs `teams.manage`, limited to the caller's buildings and systems), with tests.
3. Setup page, menu entry and first-time opening; Arabic text.
4. Security review (new read of access data), tests once, try on screen with a camera incident.

Stop before commit and merge.

## Not included

- Email settings and installation (Ahmed).
- Changing who sees what, or any role.
