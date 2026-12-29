# Stage 3 plan: escalation, on-duty schedule, time-of-day rules

Status: **APPROVED by Amr, 2026-12-29**, with the three recommendations. `DESIGN.md` §11 only names these three items, so the details below are proposals.

## In
1. **Escalation to the manager.** The team manager gets one email when a ticket is still not resolved after its due time plus a delay set on the team. The ticket shows "Escalated". The owner does not change.
2. **On-duty schedule.** Each team sets, per weekday, who is on duty in working hours and who outside them. An empty slot falls back to today's "On duty now".
3. **Rules by time of day.** A team rule gets "When": always (as today), working hours, or outside working hours.

"Working hours" are the ones the building already has (time zone, start, end, non-working days). No new setting.

## Not in
Shift times other than working / outside; holidays; rotation by week; SMS or phone; more than one escalation level; moving the deadline to working hours (due times stay calendar hours); a per-ticket deadline.

## Rules
- All ticket logic stays in `app/boxes/tickets/`; SQL in `app/boxes/db/`.
- Only team members can be put on the schedule; editing it needs `teams.manage`, in the manager's scope.
- One migration (`037`), additive. Existing teams and tickets behave as before.

## Steps (fast way, as stage 2)
| # | Who | Work |
|---|---|---|
| 1 | one builder | Migration, timer and assignment logic, team form, "Escalated" label, chat's on-duty answer uses the schedule |
| 2 | security-reviewer | Who can edit schedules, who receives the escalation |
| 3 | main session | Fixes, then unit, database and frontend checks once |

Then report and wait for Amr's OK to commit. No browser try until stage 4 ends. Branch `feature/tickets-stage3`, from `main`.

## Done when (tests)
- One escalation email per ticket, none after it is resolved, none to a manager outside the ticket's scope.
- A ticket opened in working hours and one opened outside go to the scheduled person, in the building's time zone.
- A "working hours" rule does not catch an incident outside them; the default team does.

## Decide before building
1. **When does escalation happen?** Recommended: due time plus a delay per team, default 0 hours (at the due time).
2. **Also escalate a ticket nobody started?** Recommended: no, only unresolved past due.
3. **Is working / outside working hours enough for the schedule?** Recommended: yes.
