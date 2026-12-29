# Tickets API, stage 1 (shared by backend and screens)

Written so both can be built at the same time. If the backend must differ, it updates this file and says so in its report.
Rules: `DESIGN.md` §6-§8 and the decisions in `docs/plans/work-orders/2026-12-28-tickets.md`. Times are ISO 8601 UTC strings.

## Values
- `kind`: `incident` | `request`. `status`: `new` | `in_progress` | `resolved`. `priority`: `urgent` | `normal` | `low`.
- `number`: `T-0001`. A person is `{user_id, name, email}`.

## Routes
| Route | Body / query | Returns |
|---|---|---|
| `GET /tickets` | `mine`, `status`, `incident_id`, `limit`, `offset` | `{items: [Ticket], total}` |
| `GET /tickets/options` (needs `tickets.create`) | | `{teams: [{id,name}], buildings, system_types}` (buildings/system_types as in `/teams/options`; each building also has `any_system`: whether a request may name no system) |
| `GET /tickets/{id}` | | `TicketDetail` |
| `POST /tickets` | `{title, building_id, system_type_code, equipment, priority, team_id, notes}` (`equipment` free text or null) | `TicketDetail` |
| `POST /tickets/{id}/start` | | `TicketDetail` (owner or helper; `new` to `in_progress`) |
| `POST /tickets/{id}/assign` | `{owner_user_id, helper_user_ids}` | `TicketDetail` |
| `POST /tickets/{id}/resolve` | `{reason}` | `TicketDetail` |
| `POST /tickets/{id}/reopen` | `{note}` | `TicketDetail` (status back to `in_progress`) |
| `POST /tickets/{id}/messages` | `{kind: "question"\|"answer", text}` | `TicketDetail` |

## Shapes
`Ticket`: `id, number, title, kind, status, priority, incident_id (null), building_id, building_code, system_type_code (null), equipment (null), team_id, team_name, owner (person, null), created_at, due_at, resolved_at (null), email_not_sent (bool)`

`TicketDetail` = `Ticket` plus: `helpers: [person]`, `notes`, `reason (null)`, `resolved_by (person, null)`,
`messages: [{id, kind, text, author, created_at}]`, `history: [{id, action, detail, actor (null), created_at}]`,
`assignable: [person]` (active team members and the leader; empty unless `can_assign`),
`actions: {can_start, can_assign, can_resolve, can_reopen, can_ask, can_answer}` (the server decides; the screens only read these).

## Who sees a ticket
Its team (members, leader, manager), owner, helpers, requester and the Administrator, inside their building and system
scope. A ticket with no system needs a scope that covers all systems.

## Errors
- 404: ticket missing or outside the caller's scope (same answer for both).
- 403: the ticket is visible but this person may not do that action.
- 409: wrong status. `detail` is `{code, message}`.
- 409: `POST /incidents/{id}/status` to `resolved` while the incident has an open ticket (acknowledge is allowed); `detail` is
  `{code: "INCIDENT_HAS_OPEN_TICKET", message, ticket_id, ticket_number}`.
- 422: empty reason, note or text.

## Notes
- Resolve is allowed from `new` as well as `in_progress`.
- `building_id` in `POST /tickets` is the number from `/tickets/options` `buildings[].building_id`.

## Stage 3 additions (migration 037, additive)

- Team (`GET/POST/PATCH /teams`): `escalate_after_hours` (0 to 8760, default 0); `schedule` = `[{weekday 1..7 (1 = Monday),
  working_user_id|null, outside_user_id|null}]`, members only, replaces the whole schedule; each rule has
  `when`: `always` (default) | `working` | `outside`.
- Ticket (every ticket response): `escalated` (boolean).

## Stage 4 additions (migration 038, additive)

- `POST /tickets/{id}/solution` `{"approved": true|false, "reason": "<the text shown>"}` (409 `TICKET_CHANGED` if it differs when approving): the team leader or Administrator; resolved tickets only
  (409 otherwise, 403 for other accounts, 404 out of sight). Returns the ticket. Written in the history.
- Ticket detail: `solution_approved` (boolean), `past_solutions` = `[{id, number, reason}]` (approved solutions of similar
  tickets the caller can see, newest first, at most 3; empty on a resolved ticket), `actions.can_approve`.
- Reopening a ticket removes its approval.
