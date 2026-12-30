# Tickets stage 5: roles, assignee, due time, reassign, validation

Status: **APPROVED by Amr, 2026-12-30: then "edit the ticket, test at the end".** 5.2-5.5 are built (same day), not committed; 5.1 (real email test) is left.
Source: Amr's review of the running console on 2026-12-30. Base design: `DESIGN.md`.

## Intent

The ticket screens must follow roles, let the right person set who does a ticket and by when, hand a ticket on when
it is in the wrong place or needs more people, and count a ticket as solved only when the fix is confirmed.

## Today (read in the code, 2026-12-30)

- `Tickets` and `My tickets` both need `tickets.view` (`frontend/src/components/shell/nav.ts`). Every role with
  `incidents.view` was given it (`db/migrations/036_tickets.sql`).
- A request has no assignee or due field. The owner is the on-duty person, the due time comes from the team's hours.
- Admin, team leader or team manager can change owner and helpers, within the ticket's team only, with no reason
  (`app/boxes/tickets/impl/tickets.py`, `assign`).
- `resolve` closes the ticket and its incident at once.
- Alert facts are written once and never updated (`app/boxes/db/impl/alert_rows.py`, `ON CONFLICT DO NOTHING`), so
  recovery has to be read from later events.
- The ticket emails exist (`impl/mail.py`, `impl/notify.py`). Never sent through a real mail server.

## Approaches

| Question | Options | Choice |
|---|---|---|
| Who sees which tab | By team membership; by role permission | Role permission (Amr: "authority and roles") |
| Confirming a fix | By a person only; automatic only; automatic where the system can see it, else a person | The third (Amr) |
| Email field | Choose the assignee; copy someone in; outside requester | Choose the assignee (Amr) |

## Steps, in order

### 5.1 Real email test (no code)
Start the app with real SMTP settings and accounts whose addresses Amr controls. Check: assigned, question, answer,
due soon, due, resolved (the `DESIGN.md` section 9 template), reopened, and that the link opens the ticket.
Needs from Amr: host, port, username, app password, sender address, two or three inboxes. Amr puts the password in a
local, uncommitted settings file.

Test story (Amr): one admin and two technicians with separate addresses. The admin assigns to the first
technician, who hands the ticket to the second. The hand-over needs 5.4.

### 5.2 Tabs and permissions (security review)
- New `tickets.manage`: shows `Tickets` under Administration. Administrator, and roles of leaders and managers.
- New `tickets.work`: shows `My tickets`. Technician roles. The Administrator holds it too (it must, to give roles out), and
  the tab is hidden for Administrators. `My tickets` lists only tickets the person owns or helps on.
- The server enforces both, inside the existing building and system scope.

### 5.3 Assignee and due time
- Request form, for admin, team leader and manager: optional **Assign to**, searched by email or name among the chosen
  team's members who can see that building and system. Empty means the on-duty person.
- Optional **Due** date and time, not in the past. Empty means the team's hours. The same three can change it later,
  with a history entry. The due emails follow the new time.

### 5.4 Hand on a ticket (security review)
- **Hand over** (Amr, 2026-12-30): the owner gives the ticket to another technician of the team, reason required. The new
  owner and the leader are emailed.
- **Send back** ("not mine"): owner or helper, reason required, the leader is emailed.
- **Move to another team**: admin, leader or manager, reason required.
- **Helpers from another team**: allowed if they can see the building and system.

### 5.5 Validation (security review)
- New status `Waiting for check` between `In progress` and `Resolved`.
- The solver writes cause and what was done. The incident stays open until confirmation.
- System confirmation: cameras only. Network links are left to a person (recovery events cannot be matched to a port).
  A returned or reopened ticket is always checked by a person. No data or old data never
  counts as recovered. Fire and readings such as temperature are checked by a person.
- Person confirmation: admin, leader or manager, never the solver. Approve, or return with a reason.
- The resolved email goes out after confirmation and says who or what confirmed it.

## Done 2026-12-30, after the first build

- The new console is served by the app at `/console` (v0.2 architecture); the old `/dashboard` stays. For email links set
  `FRONTEND_URL=https://<host>/console`.
- Arabic for the menu and ticket screens, with a language switch in the user menu.
- Found on a real database and fixed: camera auto-confirm never fired, because event names are stored in lowercase.
- Tried on screen: hand over, send back, move to another team, admin confirmation, Arabic.

## To settle

- Teammates' tickets: today a technician sees the whole team's. Recommended: own and helper tickets only. This changes
  `DESIGN.md` section 6.
- Ahmed: new permissions touch the role screens; real mail settings are part of installation.
