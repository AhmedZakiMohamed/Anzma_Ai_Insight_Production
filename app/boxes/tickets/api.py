"""Public contract of the Tickets box. The only module other code may import.

Teams and tickets (docs/plans/specs/tickets/DESIGN.md sections 5-8). Every function runs on the caller's cursor and never commits, so the team rows
and the role grants succeed or fail together. ``authz`` is the signed-in user's Authorization; a team outside its scope is not
listed and is "not found". The one exception is ``tick(connect, now)``, the timer's entry: it opens its own
connections and commits, one email per transaction;
and ``ticket_reads(db)``, the chat's reads, each in its own read-only transaction. Refusals are ``TeamError``, or ``IdentityRefusal`` when the Identity box refuses a role change."""
from __future__ import annotations

from app.boxes.tickets.impl.mail import tick  # noqa: F401
from app.boxes.tickets.impl.reads import TicketReads, ticket_reads  # noqa: F401
from app.boxes.tickets.impl.teams import delete_team, list_options, list_roles, list_teams, save_team, search_people, update_team  # noqa: F401
from app.boxes.tickets.impl.tickets import (add_message, approve_solution, assign, create_request, get_ticket, list_tickets, number,  # noqa: F401
                                           open_incident_ticket, open_incident_tickets, reopen, request_options, resolve, start)
from app.boxes.tickets.types import TeamError, TeamInput  # noqa: F401

CONTRACT_VERSION = "1.6.0"   # 1.6.0: request options building "any_system" (MINOR, additive). 1.5.0: approve_solution; ticket detail "solution_approved", "past_solutions", actions "can_approve" (MINOR, additive). 1.4.0: team escalation delay, on-duty schedule, rule "when"; ticket "escalated" (MINOR, additive). 1.3.0: ticket_reads (MINOR, additive)
