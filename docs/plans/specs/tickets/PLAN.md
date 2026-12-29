# Ticket System Stage 1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Teams and tickets: incidents and tech requests get a responsible team and person, with email and a resolve reason.

**Architecture:** A new `tickets` black box (public `api.py`, private `impl/`), SQL in the `db` box, routes in `app/api/tickets_api.py`. The box calls the alerts and identity boxes only through their `api.py`.

**Tech Stack:** FastAPI, PostgreSQL 16, standard-library SMTP, React + TypeScript (`frontend/`).

**Spec:** `docs/plans/specs/tickets/DESIGN.md`

## Global Constraints

- Work on a branch (`feature/tickets`). No commit, push or merge without Amr's OK; "commit" steps mean ask.
- Docker only through `scripts/test/run_integration.sh` with `ANZMA_TEST_PROJECT=anzma-boxes-*`.
- Do not edit `frontend/contract/openapi.json`, `frontend/src/api/types.ts` or `tests/characterisation/golden` without Amr's explicit OK.
- Priority from severity: critical = urgent, warning = normal, info = low.
- Status: `new`, `in_progress`, `resolved`. Ticket number format `T-0001`.
- Warning 15 minutes before due; at most 3 send retries.
- No AI chooses an incident's team.

## Review Focus

- Two detection runs at once: still one ticket per incident (database unique constraint, task 2).
- No team, or no default team, set up yet: incidents still work and the run does not fail (task 2).
- The owner is disabled or deleted: the ticket goes to the leader and stays visible (task 2).
- No SMTP settings: tickets are saved and show "not sent" (task 3).
- A request for another building than the user's scope is refused, including by guessed ticket number (task 2).

---

### Task 1: Teams (storage, API, permissions)

**Files:** Create `db/migrations/036_tickets.sql`, `app/boxes/db/impl/ticket_rows.py`, `app/boxes/tickets/{__init__,api}.py`, `app/boxes/tickets/impl/teams.py`, `app/api/tickets_api.py`, `tests/unit/test_ticket_teams.py`. Modify `app/boxes/identity/impl/rbac.py` (route table), `app/shell/` (Container and router wiring).

**Produces:**
- Tables `teams`, `team_members`, `team_rules(team_id, building_id NULL, system_type_code NULL, min_severity)`; new permissions `teams.manage` (sensitive), `tickets.create`, `tickets.view`.
- `save_team(cur, team: TeamInput, authz) -> int`, `list_teams(cur, authz) -> list[Team]`, `delete_team(cur, team_id, authz)`, `search_people(cur, text, authz) -> list[{user_id,name,email}]` (min 2 characters, max 10).
- Routes `GET/POST /teams`, `PATCH/DELETE /teams/{id}`, `GET /teams/people?q=`.

- [ ] Write failing tests: `test_adding_member_needs_users_manage`, `test_member_gets_team_role`, `test_only_one_default_team`, `test_people_search_returns_only_name_and_email`, `test_role_without_resolve_gives_warning`.
- [ ] Run `.venv/Scripts/python.exe -m pytest tests/unit/test_ticket_teams.py -q`; expect fail.
- [ ] Implement. Role grants go through the identity box's existing escalation guard, never direct SQL.
- [ ] Run the tests and `tests/unit/test_box_boundaries.py`; expect pass.
- [ ] security-reviewer checks this task.

### Task 2: Tickets

**Files:** Create `app/boxes/tickets/impl/{tickets,assignment}.py`, `tests/unit/test_ticket_assignment.py`, `tests/unit/test_ticket_lifecycle.py`. Modify `036_tickets.sql`, `ticket_rows.py`, `tickets_api.py`, `app/api/alerts_api.py`, `rbac.py`.

**Consumes:** task 1; `alerts` box `list_incidents`, status change.

**Produces:**
- Tables `tickets` (unique `incident_id` where not null), `ticket_helpers`, `ticket_messages`, `ticket_history`.
- `pick_team(rules, building_id, system_type, severity) -> team_id | None` (building+system beats one of them beats neither; tie or none = default).
- `open_incident_tickets(cur) -> int` (idempotent), `create_request(cur, data, authz)`, `assign(cur, ticket_id, owner, helpers, authz)`, `resolve(cur, ticket_id, reason, authz)`, `reopen(cur, ticket_id, note, authz)`, `ask(...)`, `answer(...)`.
- Routes `GET/POST /tickets`, `GET /tickets/{id}`, `POST /tickets/{id}/{assign,resolve,reopen,messages}`.

- [ ] Write failing tests: `test_most_specific_rule_wins`, `test_no_match_goes_to_default`, `test_second_run_creates_no_duplicate`, `test_resolve_needs_reason`, `test_resolve_also_resolves_incident`, `test_reopen_leaves_incident_resolved`, `test_incident_with_open_ticket_refuses_direct_resolve` (409 with the ticket number), plus the Review Focus cases for this task.
- [ ] Run; expect fail. Implement. Run; expect pass.
- [ ] security-reviewer checks scope on every route.

### Task 3: Timer and email

**Files:** Create `app/boxes/tickets/impl/notify.py`, `tests/unit/test_ticket_notify.py`. Modify `app/boxes/identity/api.py` and `impl/email_service.py` (add a public plain send), `app/shell/app.py` (a tick like `_discovery_loop`), `app/boxes/config` (tick seconds, default 60).

**Consumes:** `open_incident_tickets`. Detection already runs on a timer (`app/boxes/alerts/impl/box.py`, `_feed`); do not call it again.

**Produces:** table `ticket_emails` (outbox: recipient, kind, attempts, sent_at, unique per ticket+kind+recipient+event); `tick(now)` = open tickets, queue due warnings, send pending.

- [ ] Write failing tests with a fake transport and fixed clock: `test_resolved_email_matches_template` (exact text from DESIGN §9), `test_early_and_late_wording`, `test_failed_send_retries_three_times_then_not_sent`, `test_warning_sent_once`, `test_recipient_outside_scope_gets_nothing`.
- [ ] Run; expect fail. Implement. Run; expect pass.

### Task 4: Screens

**Files:** Create `frontend/src/features/tickets/{TicketsPage,MyTicketsPage,TicketDrawer,RequestDialog}.tsx`, `frontend/src/features/teams/{TeamsPage,TeamForm}.tsx`, `frontend/src/api/hooks/{useTickets,useTeams}.ts`. Modify `components/shell/nav.ts`, routes, i18n, incident drawer.

**Consumes:** routes of tasks 1 and 2. Response types are written by hand in `frontend/src/api/models/` (see Global Constraints).

- [ ] Tell Ahmed before editing shared screens.
- [ ] Write failing tests: countdown shows "late by" after due; Resolve disabled without a reason; people field fills from search; incident with a ticket links to it.
- [ ] Run `npm test` in `frontend/`; expect fail. Implement following the existing drawers and admin dialogs. Run tests, type check and lint; expect pass.
- [ ] Check in the browser: create a team, create a request, resolve it.

### Task 5: Whole-stage check

- [ ] Full `tests/unit tests/contract`; compare failures with the known pre-existing ones.
- [ ] DB run with `scripts/test/run_integration.sh`; expect `failed=0`.
- [ ] Record in the report: email not tried on a real mail server unless one was provided.
- [ ] Run `graphify update .`; ask Amr before committing.
