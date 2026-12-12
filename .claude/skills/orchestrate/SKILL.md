---
name: orchestrate
description: Use when the owner asks to organize or run the team of agents on a goal, feature or task ("organize the agents", "who does what", "get the agents working on X", "run the work order", "next step"), or when a task clearly needs more than one agent. Requires the work-organizer and work-auditor agents in the project's .claude/agents.
---

# Orchestrate: run the agent team from a work order

## Core principle
The main session is the only place that can start agents, so it is the conductor. `work-organizer` writes the plan, the owner approves it, then **one step at a time**: the assigned agent does the step, `work-auditor` checks it, the owner sees the result and says go before the next step. Silence is never approval.

## The loop

**1. Get the work order.**
- If an approved work order for this goal already exists (e.g. `docs/plans/work-orders/`), use it; go to 3.
- Otherwise start `work-organizer` with the owner's goal in their own words plus anything the conversation already decided. It returns a DRAFT work order.

**2. Get approval.**
- Show the owner the work order: the questions first, then the steps table.
- Stop and wait. Start nothing until the owner answers the questions and approves (or edits) the order.
- Once approved, save it where the project keeps plans (`docs/plans/work-orders/<YYYY-MM-DD>-<slug>.md` if that folder exists or the owner agrees; otherwise ask where). Set its Status to APPROVED.

**3. Run exactly one step.**
- Take the first PENDING step whose dependencies are ACCEPTED.
- Start its agent with a brief containing: the step row (task, inputs, done-when, boundaries), the files/doc paths it needs, what earlier steps produced, and the project's standing rules (no commits/pushes, which stacks/ports are allowed, graphify-first if the project uses it).
- Mark the step IN PROGRESS in the work order file.

**4. Audit that step.**
- Start `work-auditor` with: the step row, the agent's report, and where the changes are (diff, files, test output).
- If the auditor names a specialist (security-reviewer, analytics-verifier, qa-gatekeeper), that is a separate next step — propose it, don't run it unasked.

**5. Report and wait.**
Tell the owner, briefly:
- Step # and agent; what it produced (files).
- Auditor verdict (ACCEPT / FIX FIRST / REJECT) and the top problems.
- Your recommendation for what happens next (the next step, a fix by the same agent, or a question).
Update the step's Status in the work order (ACCEPTED / NEEDS FIX / REJECTED) with a link to the audit. Then stop until the owner says go.

**6. Fix or continue.**
- FIX FIRST or REJECT: on the owner's go, send the same agent the auditor's problems, then audit again (back to 4).
- ACCEPT: on the owner's go, next step (back to 3).
- When all steps are ACCEPTED: start `plan-keeper` to record the outcome, and report what is done, what was verified, and what remains.

## Parallel steps
Only when the work order marks read-only steps "can run in parallel" **and** the owner says to run them together. Builders that edit code never run at the same time on the same files; separate builders need separate git worktrees.

## Red flags — stop
| Thought | Reality |
|---|---|
| "I'll launch step 1 now unless they object" | No. Wait for an explicit go. |
| "The owner is busy, I'll run steps 1–3 together" | One step, then report. Busy owners need short reports, not skipped gates. |
| "The agent said tests pass, good enough" | That's a claim. The auditor verifies it. |
| "Small step, skip the audit" | Every change step is audited. Read-only reports may be reviewed by the owner directly. |
| "The organizer assigned an agent we don't have" | Fix the work order with the organizer; never invent an agent. |
| "This decision is obvious, I'll pick" | Scope, security, data, promises, architecture → ask the owner. |

## Quick reference
| Need | Agent |
|---|---|
| Plan who/what/order | work-organizer |
| Check a finished step | work-auditor |
| Scope / promise check | spec-guardian |
| Security / data scope | security-reviewer |
| Numbers / KPIs | analytics-verifier |
| Tests, PASS/FAIL record | qa-gatekeeper |
| Record status and decisions | plan-keeper |
