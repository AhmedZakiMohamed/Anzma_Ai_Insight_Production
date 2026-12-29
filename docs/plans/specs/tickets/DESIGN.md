# Ticket system: design

Status: **APPROVED by Amr, 2026-12-28.** No code is written. Stage 1 plan: `PLAN.md`.
Date: 2026-12-28.

## 1. Why

Incidents can be acknowledged and resolved, but nobody owns them. A ticket says which team and which person is
responsible, how long they have, and what was done. Amr reports that the CEO sees a ticket system as a selling point
in Egypt. This is a feature for a technical team, not a company help desk.

## 2. Scope

**In:** teams, incident tickets (automatic), request tickets (upgrade or check, opened by the tech team), assignment,
"My tickets" with a countdown, questions inside a ticket, resolve with a written reason, reopen, email, chatbot help.

**Not in:** non-technical requests (for example presales), reading replies from email, attachments, outside
contractors without accounts, WhatsApp or SMS, control of equipment.

## 3. What exists today (read in the code, 2026-12-28)

- Incidents have status `open / acknowledged / resolved` and no assignee. **Resolved is final**
  (`app/boxes/alerts/impl/incident_engine.py`, `TRANSITIONS`).
- The app already runs detection on a timer and creates incidents itself (`app/boxes/alerts/impl/box.py`, `_feed`,
  started in `app/shell/app.py`). `POST /alerts/run` also runs it on demand. (An earlier draft said there was no
  schedule; that was wrong.)
- Roles carry permissions and building/system scopes (`db/migrations/017_users_roles_rbac.sql`). Ahmed built the admin
  screens (`frontend/src/components/admin/`). There are no teams.
- SMTP email exists for invitations and password reset (`app/boxes/identity/impl/email_service.py`). Not verified
  against a real mail server.
- A background loop already runs discovery (`app/shell/app.py`, `_discovery_loop`).

## 4. Approaches considered

| Approach | Trade-off | Choice |
|---|---|---|
| Add assignee fields to incidents | Smallest, but no requests, history or reopen | No |
| **Tickets on top of incidents** | New tables and screens; incidents stay as they are | **Chosen by Amr** |
| Connect an outside help-desk product | Mature, but another system to install and pay for | No |

Assignment uses rules the customer sets. The AI does not pick the team for an incident.

**Structure (Amr, 2026-12-28):** the ticket system is its own black box (`app/boxes/tickets/`, public `api.py`, private
`impl/`) with its own API routes (`app/api/tickets_api.py`). Teams live in the same box. All SQL stays in the DB box,
and other boxes reach tickets only through its `api.py`.

## 5. Teams

A new **Teams** tab beside Ahmed's Users and Roles screens.

| Field | Meaning |
|---|---|
| Team name | Chosen by the customer |
| Helps with | One or two lines; the chatbot uses it |
| Authority | One existing role. Members get that role |
| Members, team leader, manager | Existing accounts, picked by typing a name or email |
| Gets | Buildings, systems and lowest severity whose incidents come to this team |
| Time allowed | Hours for urgent, normal and low tickets |
| On duty now | One member |
| Default team | Exactly one team catches incidents no rule matches |
| Notes | Free text |

- Adding a member gives them access, so it needs `users.manage` as well as the new `teams.manage`.
- Removing a member asks whether to remove the role too.
- The form warns if the role cannot see, or cannot resolve, the incidents the team receives.
- Name and email search returns only name and email.

## 6. Tickets

Fields: number (`T-0001`), title, kind (incident or request), incident link, building, system, equipment, priority,
team, owner (one), helpers (none or more), start, due, status, notes, reason, history.

Status: `New → In progress → Resolved`. The team leader can reopen a resolved ticket.

**Incident ticket**
1. The app already runs detection on a timer; the ticket box opens tickets for new incidents (do not add a second
   detection run).
2. Each new incident gets one ticket. An existing ticket is not duplicated when more alerts join the incident.
3. Team: the most specific matching rule; a tie or no match goes to the default team.
4. Owner: the person on duty. The leader can change it.
5. Priority: critical = urgent, warning = normal, info = low. Priority rises if the incident's severity rises.
6. Due: creation time plus the team's allowed hours.

**Request ticket:** someone with `tickets.create` fills in the form, on screen or through the chatbot.

**Who can do what**

| Action | Who |
|---|---|
| See a team's tickets | Its members, leader and manager, within their building/system scope |
| Resolve, ask a question | Owner and helpers |
| Change owner, answer, reopen | Team leader |

## 7. My tickets

The member sees their open tickets with details, the incident's evidence, and a countdown. After the due time the
timer keeps counting and shows how late it is. The member gets a warning 15 minutes before the due time.

Questions are saved in the ticket. The leader gets an email with a link and answers in the dashboard.

## 8. Resolve

The member writes one field: **cause and what was done** (required). Their name and email come from the signed-in
account.

- The ticket becomes Resolved and **its incident is marked resolved too** (Amr's decision).
- This needs `incidents.resolve`, the same as today.
- While an incident has an open ticket, the Incidents screen sends the user to the ticket to resolve it.
- Because a resolved incident is final, **reopening a ticket reopens the ticket only**. If the alarm happens again, a
  new incident and ticket are created.

## 9. Email

| When | To |
|---|---|
| Ticket assigned or owner changed | Owner and helpers |
| Question asked / answered | Team leader / the person who asked |
| 15 minutes before due, and at due | Owner; leader as well at due |
| Resolved | Team leader and manager |
| Reopened | Owner and helpers |

Resolved email. Only the text in angle brackets changes, and the member writes only the reason.

```
Subject: Solved: <title> (<number>)

Dear <leader> and <manager>,

The incident has been solved.

Incident:  <title>
Happened:  <time>
Solved by: <name> (<email>)
Solved at: <time>, <early by … | late by …>
Reason:    <cause and what was done>

Regards,
Anzma AI Insight
```

For a request ticket, "incident" reads "request". Early means resolved before the due time, late means after.

- An email goes only to someone whose scope covers that building and system.
- If sending fails, the ticket is kept, shows **not sent**, and the app tries again up to 3 times.

## 10. Chatbot

- Answers who handles what (rules and "helps with"), who is on duty, ticket owner, status and time left.
- "What should I do?" uses the recommended actions already stored for the alert and the reasons written on similar
  resolved tickets. It does not invent steps.
- It can prepare a request ticket. The user sees the filled form and confirms. The confirm button calls the normal
  ticket API with the user's own permissions, so **the model itself writes nothing**.
- It answers only with tickets the user is allowed to see.

## 11. Stages

Each stage is usable on its own, and nothing is committed without Amr's OK.

| Stage | Contents | Agents |
|---|---|---|
| 1 | Teams, tickets, automatic assignment, My tickets, resolve, reopen, email | software-engineer, console-engineer, security-reviewer, qa-gatekeeper |
| 2 | Chatbot answers and ticket preparation | chat-orchestrator, security-reviewer |
| 3 | Escalation to the manager, on-duty schedule, rules by time of day | software-engineer, console-engineer |
| 4 | Suggestions from past tickets, a person approves | software-engineer |

`work-auditor` checks each step. Each agent file in `.claude/agents/` names the skills it uses.

## 12. To settle before building

1. **Ahmed.** Teams sit beside his admin screens, and alert delivery (C5) is his in
   `docs/plans/PHASE1_SCOPE_CEO_CLARIFICATIONS_2026-12-08.md` (R3-7). Agree who builds what.
2. **CEO scope.** The v0.2 documents do not include a ticket system. Record it as an addition.
3. **Mail server.** Email needs SMTP settings at each customer (Ahmed's installation work).

## 13. Choices I made that you did not ask for

Check these: time allowed set per team by priority; statuses reduced to three; 15-minute warning; 3 send retries;
resolving from the Incidents screen redirects to the ticket; removing a member asks about the role.
