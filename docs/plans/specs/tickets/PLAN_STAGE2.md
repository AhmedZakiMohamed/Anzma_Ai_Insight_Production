# Stage 2 plan: tickets in the chat

Status: **APPROVED by Amr, 2026-12-29**, with the three recommendations. Built the fast way (work order decision 18): one builder replaces steps 1-3; the browser try moves to the end of stage 4. Source: `DESIGN.md` §10 and §11 (on `main`).

## In
1. **Who handles this?** The chat answers from team rules and "helps with", and names who is on duty.
2. **Ticket status.** Owner, status and time left of a ticket, and "my open tickets".
3. **What should I do?** Only the recommended actions stored for the alert, and the reasons written on similar resolved tickets. Nothing invented; if there is nothing, it says so.
4. **Prepare a request ticket.** The chat opens the request form already filled. The user presses Create. The model writes nothing.

## Not in
Creating, resolving, assigning or messaging from chat; escalation and schedules (stage 3); suggestions learned from past tickets (stage 4); new screens.

## Rules
- The chat shows only what the signed-in user can already see (ticket visibility and building/system scope).
- The chat box reaches tickets only through `app/boxes/tickets/api.py`.
- Answers work in Arabic and English, like the other chat tools.
- No database migration is expected.

## Steps (one agent after another, no testing while building)
| # | Agent | Work | Main files |
|---|---|---|---|
| 1 | software-engineer | Read functions for chat: who handles (building, system), similar resolved tickets | `app/boxes/tickets/` |
| 2 | chat-orchestrator | Chat tools for items 1-3, following `get_equipment_status`; draft request for item 4 | `app/boxes/chat/impl/` (new `ticket_tools.py`; `access.py`, `tool_outcomes.py`, `conversation.py`) |
| 3 | console-engineer | "Open request form" button in the chat, pre-filled | `frontend/src/components/chat/`, `frontend/src/features/tickets/RequestDialog.tsx` |
| 4 | security-reviewer | Scope leaks, prompt injection from ticket text (title, notes, reasons) | read-only |
| 5 | main session | Test once: unit, database runner, short browser try | |

Then commit (with Amr's OK) and report. Work on branch `feature/tickets-stage2`, from `main`. No `work-auditor` until all stages are done (decision 16).

## Done when
- Each of the four items works in the browser for an Administrator and for a technician.
- A technician gets no ticket, team or person outside their scope (test).
- Creating a request from chat needs the user's click and `tickets.create` (test).

## Decide before building
1. **May any user with `tickets.view` see a team's name, "helps with" and on-duty person in chat?** Recommended: yes, the person's name only (no email), and only teams that handle buildings and systems in the user's scope. This widens who can see staff names.
2. **Should these answers work without the AI model?** Recommended: clear questions (status, my tickets, who handles) are answered without it, as equipment status is today.
3. **What counts as a similar ticket?** Recommended: same system and same equipment, newest 3.

## Not checked
How well a real model picks these tools, in either language. Stage testing uses the test model; a real-model try needs more free memory or a hosted model.

## After the security review (2026-12-29)
- Ticket chat for building- or system-restricted users needs `CHAT_MODE=conversation`; in the default router mode the existing access gate answers 403 first. Not changed (it would loosen a security gate).
- The default team is shown only when no team rule matches.
