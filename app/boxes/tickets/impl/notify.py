"""Text of the ticket emails (DESIGN.md section 9). Each function returns (subject, body); nothing is sent here.

``kind`` is "incident" or "request". Times are printed as given, so pass them in the reader's time zone."""
from __future__ import annotations

from datetime import datetime


def _line(text: str) -> str:
    """One line: a title or name must not add header lines to a subject, or field lines to a body."""
    return " ".join(text.split())


def _field(label: str, value: str) -> str:
    # continuation lines are indented so typed text cannot pose as another field
    return f"{label + ':':<11}" + ("\n" + " " * 11).join(value.strip().splitlines())


def _time(value: datetime) -> str:
    return f"{value:%Y-%m-%d %H:%M %Z}".strip()


def _timing(solved_at: datetime, due: datetime) -> str:
    seconds = (solved_at - due).total_seconds()
    if not seconds:
        return "on time"
    minutes = int(abs(seconds)) // 60
    days, hours, minutes = minutes // 1440, minutes // 60 % 24, minutes % 60
    length = " ".join(f"{n} {unit}" for n, unit in ((days, "d"), (hours, "h"), (minutes, "min")) if n)
    return f"{'late' if seconds > 0 else 'early'} by {length or 'less than 1 min'}"


def _mail(subject_start: str, title: str, number: str, dear: str, *blocks: str) -> tuple[str, str]:
    body = "\n\n".join((f"Dear {dear},", *blocks, "Regards,\nAnzma AI Insight"))
    return f"{subject_start}: {_line(title)} ({number})", body


def _notice(subject_start: str, sentence: str, kind: str, title: str, number: str, name: str,
            label: str, value: str, link: str) -> tuple[str, str]:
    fields = [_field(kind.capitalize(), _line(title)), _field(label, value)]
    if link:
        fields.append(_field("Open", link))
    return _mail(subject_start, title, number, _line(name), sentence, "\n".join(fields))


def assigned_email(kind: str, title: str, number: str, name: str, due: datetime, link: str = ""):
    return _notice("Assigned", f"This {kind} is assigned to you.", kind, title, number, name,
                   "Due", _time(due), link)


def question_email(kind: str, title: str, number: str, name: str, asker: str, question: str, link: str):
    """To the team leader, who answers in the dashboard, so the link is required."""
    return _notice("Question", f"{_line(asker)} asked a question.", kind, title, number, name,
                   "Question", question, link)


def answer_email(kind: str, title: str, number: str, name: str, answer: str, link: str = ""):
    return _notice("Answer", "Your question has an answer.", kind, title, number, name, "Answer", answer, link)


def due_soon_email(kind: str, title: str, number: str, name: str, due: datetime, link: str = ""):
    return _notice("Due soon", f"This {kind} is due soon.", kind, title, number, name, "Due", _time(due), link)


def due_email(kind: str, title: str, number: str, name: str, due: datetime, link: str = ""):
    return _notice("Due now", f"This {kind} has reached its due time.", kind, title, number, name,
                   "Due", _time(due), link)


def escalated_email(kind: str, title: str, number: str, name: str, due: datetime, link: str = ""):
    """To the team manager."""
    return _notice("Escalated", f"This {kind} is not resolved after its due time.", kind, title, number, name,
                   "Due", _time(due), link)


def reopened_email(kind: str, title: str, number: str, name: str, note: str, link: str = ""):
    return _notice("Reopened", f"This {kind} was reopened.", kind, title, number, name, "Note", note, link)


def handed_over_email(kind: str, title: str, number: str, name: str, actor: str, reason: str, link: str = ""):
    """To the team leader."""
    return _notice("Handed over", f"{_line(actor)} gave this {kind} to another person.", kind, title, number, name,
                   "Reason", reason, link)


def sent_back_email(kind: str, title: str, number: str, name: str, actor: str, reason: str, link: str = ""):
    """To the team leader, who chooses who does it."""
    return _notice("Sent back", f"{_line(actor)} sent this {kind} back.", kind, title, number, name, "Reason", reason, link)


def validate_email(kind: str, title: str, number: str, name: str, actor: str, reason: str, link: str = ""):
    """To the leader and manager."""
    return _notice("Please check", f"{_line(actor)} reports this {kind} as done. Please check it.", kind, title, number,
                   name, "Reason", reason, link)


def returned_email(kind: str, title: str, number: str, name: str, actor: str, note: str, link: str = ""):
    return _notice("Returned", f"{_line(actor)} returned this {kind}: it is not done yet.", kind, title, number, name,
                   "Note", note, link)


def resolved_email(kind: str, title: str, number: str, leader: str | None, manager: str | None,
                   happened: datetime, solver_name: str, solver_email: str, solved_at: datetime,
                   due: datetime, reason: str, confirmed_by: str = "") -> tuple[str, str]:
    dear = " and ".join(dict.fromkeys(_line(n) for n in (leader, manager) if n)) or "team"
    fields = "\n".join((
        _field(kind.capitalize(), _line(title)),
        _field("Happened", _time(happened)),
        _field("Solved by", f"{_line(solver_name)} ({_line(solver_email)})"),
        _field("Solved at", f"{_time(solved_at)}, {_timing(solved_at, due)}"),
        _field("Reason", reason),
    ))
    if confirmed_by:
        fields += f"\nConfirmed by: {_line(confirmed_by)}"
    return _mail("Solved", title, number, dear, f"The {kind} has been solved.", fields)
