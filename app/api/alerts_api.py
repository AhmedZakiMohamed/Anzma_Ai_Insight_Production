"""HTTP edge of the Alerts & Incidents box: the incident routes, ``/alerts/run``, ``/alerts/{id}/explain`` and the legacy
manual-write route ``POST /alerts`` (moved from ``app/main.py``; paths, validators, status codes and bodies unchanged).
``POST /events`` is in ``ingestion_api.py``; the request validation both share is in ``wire_validation.py`` (G-84)."""
import logging
from datetime import datetime, timezone
from typing import Any, Callable

from fastapi import APIRouter, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field, field_validator, model_validator

from app.boxes.alerts.api import (AlertNotFound, AlertsAPI, DuplicateAlert, IncidentNotFound, UnknownAsset,
                                  UnknownBuilding, UnknownRule)
from app.boxes.db.api import OPERATIONAL_ERRORS, DbUnavailable
from app.boxes.identity.api import rbac
from app.api.operational_response_models import (AlertDetectResponse, AlertExplainResponse, IncidentDetailResponse,
                                                 IncidentEvidenceResponse, IncidentListResponse)
from app.api.wire_validation import FUTURE_TOLERANCE, as_utc, normalize_severity

logger = logging.getLogger("anzma")
# a lost / unreachable database from either driver, or from the Day 2 adapter, is a 503, never a crash
DB_ERRORS = (*OPERATIONAL_ERRORS, DbUnavailable)


def _db_unavailable(exc: Exception) -> HTTPException:
    logger.warning("database error: %s", type(exc).__name__)  # driver text can carry credentials
    return HTTPException(status_code=503, detail="Database unavailable")


class IncidentStatusIn(BaseModel):
    status: str


class AlertCreate(BaseModel):
    rule_id: str                                         # must be a key of alert_config.RULES
    asset_id: int
    severity: str                                        # INFO | WARNING | CRITICAL (any case)
    summary: str = Field(min_length=1, max_length=2000)
    title: str | None = Field(default=None, max_length=200)   # default: "<rule title> - <asset name>"
    first_ts: datetime
    last_ts: datetime | None = None                      # default: first_ts
    facts: dict[str, Any] = Field(default_factory=dict)  # optional measured facts, kept in alerts.evidence

    @field_validator("severity")
    @classmethod
    def _severity(cls, v):
        return normalize_severity(v)

    @model_validator(mode="after")
    def _times(self):
        self.first_ts = as_utc(self.first_ts)
        self.last_ts = as_utc(self.last_ts) if self.last_ts else self.first_ts
        if self.last_ts < self.first_ts:
            raise ValueError("last_ts must not be before first_ts")
        if self.last_ts > datetime.now(timezone.utc) + FUTURE_TOLERANCE:
            raise ValueError("timestamps in the future are rejected")
        return self


def create_router(alerts: AlertsAPI, open_ticket: Callable[[int], int | None] | None = None) -> APIRouter:
    """``open_ticket``: incident_id -> id of its unresolved ticket; wired by the shell, so Alerts needs no Tickets import."""
    router = APIRouter()

    @router.get("/incidents", response_model=IncidentListResponse)
    def list_incidents(building: str | None = Query(default=None), system_type: str | None = Query(default=None)):
        try:
            return {"incidents": alerts.list_incidents(building_code=building,
                                                       system_type=rbac.normalize_system(system_type))}
        except UnknownBuilding as exc:
            raise HTTPException(status_code=400, detail=exc.message)
        except DB_ERRORS as exc:
            raise _db_unavailable(exc)

    @router.get("/incidents/{incident_id}", response_model=IncidentDetailResponse)
    def get_incident(incident_id: int):
        try:
            return alerts.get_incident(incident_id)
        except IncidentNotFound as exc:
            raise HTTPException(status_code=404, detail=exc.message)
        except DB_ERRORS as exc:
            raise _db_unavailable(exc)

    @router.get("/incidents/{incident_id}/evidence", response_model=IncidentEvidenceResponse)
    def get_incident_evidence(incident_id: int):
        try:
            return alerts.incident_evidence(incident_id)
        except IncidentNotFound as exc:
            raise HTTPException(status_code=404, detail=exc.message)
        except DB_ERRORS as exc:
            raise _db_unavailable(exc)

    @router.post("/incidents/{incident_id}/status", tags=["Incidents"], response_model=IncidentDetailResponse)
    def set_incident_status(incident_id: int, body: IncidentStatusIn):
        """Move an incident along open -> acknowledged -> resolved (resolved is final); its alerts follow."""
        ticket_id = open_ticket(incident_id) if open_ticket and body.status == "resolved" else None
        if ticket_id is not None:
            number = f"T-{ticket_id:04d}"
            raise HTTPException(status_code=409, detail={
                "code": "INCIDENT_HAS_OPEN_TICKET", "ticket_id": ticket_id, "ticket_number": number,
                "message": f"This incident has the open ticket {number} (id {ticket_id}). Resolve it there."})
        try:
            return alerts.set_incident_status(incident_id, body.status)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc))
        except DB_ERRORS as exc:
            raise _db_unavailable(exc)

    @router.post("/alerts/{alert_id}/explain", response_model=AlertExplainResponse)
    def explain_alert(alert_id: int, use_llm: bool = Query(default=False)):
        try:
            return alerts.explain_alert(alert_id, use_llm=use_llm)
        except AlertNotFound as exc:
            raise HTTPException(status_code=404, detail=exc.message)
        except DB_ERRORS as exc:
            raise _db_unavailable(exc)

    @router.post("/alerts/run", tags=["Alerts"], response_model=AlertDetectResponse)
    def run_detection(hours: int | None = Query(default=None, ge=1, le=720)):
        """Run the alert rules over the stored data and group the alerts into incidents. Safe to repeat: alerts that
        already exist are not duplicated. The live dashboard receives any new alert through Socket.IO."""
        try:
            return jsonable_encoder(alerts.detect(hours=hours))
        except DB_ERRORS as exc:
            raise _db_unavailable(exc)

    @router.post("/alerts", status_code=201, tags=["Alerts"])
    def create_alert(body: AlertCreate):
        """Store one alert by hand (same table, same shape as the rule engine's alerts) and group it into an incident."""
        try:
            return jsonable_encoder(alerts.create_alert(
                rule_id=body.rule_id, asset_id=body.asset_id, severity=body.severity, summary=body.summary,
                title=body.title, first_ts=body.first_ts, last_ts=body.last_ts, facts=body.facts))
        except (UnknownRule, UnknownAsset) as exc:
            raise HTTPException(422, exc.message)
        except DuplicateAlert as exc:
            raise HTTPException(409, exc.message)
        except DB_ERRORS as exc:
            raise _db_unavailable(exc)

    return router
