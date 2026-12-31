"""\"Ask Anzma\": a signed-in client user sends a question or a visit request to Anzma by email."""
from __future__ import annotations

import logging
from datetime import date
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from app.boxes.identity import api as identity

log = logging.getLogger("anzma.support")


class AskBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["question", "visit"]
    subject: str = Field(min_length=3, max_length=150, pattern=r"^[^\r\n\x00]+$")
    message: str = Field(min_length=3, max_length=4000)
    visit_date: date | None = None


class AskSent(BaseModel):
    sent: bool


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


def create_router(db) -> APIRouter:
    router = APIRouter()

    @router.post("/support/ask", response_model=AskSent)
    def ask(body: AskBody, request: Request):
        principal = getattr(request.state, "principal", None)
        if principal is None or principal.kind != "user":
            raise _error(403, "AUTH_FORBIDDEN", "Sign in with a user account to contact Anzma.")
        # shortcut: no send limit; only signed-in users reach this. Add one if it is ever abused.
        try:
            settings = identity.mail_settings()
            if not settings.support_email:
                raise ValueError("ANZMA_SUPPORT_EMAIL is not set")
            what = "Visit request" if body.kind == "visit" else "Question"
            text = (f"{what} from {principal.email}\n"
                    f"System: {settings.frontend_url}\n"
                    + (f"Preferred visit date: {body.visit_date.isoformat()}\n" if body.visit_date else "")
                    + f"\n{body.message}\n")
            identity.send_plain_email(settings.support_email, f"[{what}] {body.subject}", text, settings=settings)
        except Exception as exc:   # no address, server text or message body in the log
            log.warning("support request not sent (%s)", type(exc).__name__)
            raise _error(503, "SUPPORT_MAIL_UNAVAILABLE",
                         "The message could not be sent. Email or call Anzma directly.") from None
        conn = None
        try:
            conn = db.connection()
            with conn.cursor() as cur:
                identity.record_audit(cur, principal, action="support.asked", target_type="support",
                                      target_id=body.kind, detail={"subject": body.subject},
                                      source_ip=request.client.host if request.client else None)
            conn.commit()
        except Exception as exc:   # already sent: a failed audit row must not make the person send it twice
            log.warning("support request audit not written (%s)", type(exc).__name__)
        finally:
            if conn is not None:
                conn.close()
        return AskSent(sent=True)

    return router
