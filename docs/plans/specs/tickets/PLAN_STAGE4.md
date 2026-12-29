# Stage 4 plan: suggestions from past tickets, a person approves

Status: **APPROVED by Amr, 2026-12-29**, with the two recommendations. `DESIGN.md` §11 gives only the title, so the details below are proposals.

## Today
The chat already quotes the reasons written on the newest 3 similar resolved tickets (same building, system and equipment). Nobody has checked those reasons, and the ticket screen does not show them.

## In
1. **Approve a solution.** The team leader marks a resolved ticket's "cause and what was done" as an approved solution, and can remove the mark.
2. **Suggestions on the ticket.** An open ticket shows "Past solutions": approved ones from similar tickets, with their ticket number.
3. **Chat.** "What should I do?" lists approved solutions first, labelled. Unapproved ones stay, labelled "not reviewed".

## Not in
AI-written advice or summaries; editing the text of a solution; suggesting team rules or owners; a knowledge-base screen; matching on wording.

## Rules
- A user sees a suggestion only if they can already see the ticket it came from.
- Approval needs: leader of that ticket's team, or Administrator. It is written in the ticket history.
- Past text is untrusted: shown as plain text, never sent to the model.
- One migration (`038`), additive.

## Steps (fast way, as stages 2 and 3)
| # | Who | Work |
|---|---|---|
| 1 | one builder | Migration, approve route, ticket screen, chat labels |
| 2 | security-reviewer | Who can approve, who can read a past solution |
| 3 | main session | Fixes, then unit, database and frontend checks once |
| 4 | main session | One browser try for stages 2-4 |
| 5 | work-auditor | The final audit of all stages |

Commit and merge only with Amr's OK. Branch `feature/tickets-stage4`, from `main`.

## Done when (tests)
- Only the team leader or Administrator can approve; others get refused.
- A user outside the source ticket's scope never sees its solution.
- A new ticket on the same equipment shows the approved solution.

## Decide before building
1. **Who approves?** Recommended: the team leader or Administrator.
2. **Should the chat still show unapproved reasons?** Recommended: yes, labelled "not reviewed", so it is not empty at the start.

## No change to who sees what
Team members already see their team's tickets within their scope (`tickets.py`, `_visible`), so they see its past solutions. Solutions from other teams' tickets stay hidden.
