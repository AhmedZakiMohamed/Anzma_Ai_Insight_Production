"""HTTP edge of the Alerts & Incidents box: the incident routes, ``/alerts/run``, ``/alerts/{id}/explain`` and the legacy
manual-write routes ``POST /alerts`` and ``POST /events`` (moved from ``app/main.py``; paths, validators, status codes and
bodies unchanged). ``POST /events`` belongs to the Ingestion box (it only calls ``ingest.create_event``); it lives here
because it shares the request validation of ``POST /alerts`` (G-84)."""
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field, field_validator, model_validator

from app.boxes.alerts.api import (AlertNotFound, AlertsAPI, DuplicateAlert, IncidentNotFound, UnknownAsset,
                                  UnknownBuilding, UnknownRule)
from app.boxes.db.api import OPERATIONAL_ERRORS, DbUnavailable
from app.boxes.ingestion.api import EventConflict, EventInvalid, EventUnavailable, IngestAPI
from app.boxes.identity.api import rbac

logger = logging.getLogger("anzma")
# a lost / unreachable database from either driver, or from the Day 2 adapter, is a 503, never a crash
DB_ERRORS = (*OPERATIONAL_ERRORS, DbUnavailable)

SEVERITIES = ("INFO", "WARNING", "CRITICAL")
FUTURE_TOLERANCE = timedelta(minutes=5)          # same rule as API_CONTRACT.md: now + 5 min at most


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("timestamp must include a timezone, e.g. 2026-11-11T08:00:00Z")
    return value.astimezone(timezone.utc)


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
        v = v.upper()
        if v not in SEVERITIES:
            raise ValueError("severity must be INFO, WARNING or CRITICAL")
        return v

    @model_validator(mode="after")
    def _times(self):
        self.first_ts = _utc(self.first_ts)
        self.last_ts = _utc(self.last_ts) if self.last_ts else self.first_ts
        if self.last_ts < self.first_ts:
            raise ValueError("last_ts must not be before first_ts")
        if self.last_ts > datetime.now(timezone.utc) + FUTURE_TOLERANCE:
            raise ValueError("timestamps in the future are rejected")
        return self


class EventCreate(BaseModel):
    asset_id: int
    event_type: str                                      # event_types.name, e.g. "door_forced" (any case)
    ts: datetime
    severity: str = "INFO"
    details: dict[str, Any] | None = None

    @field_validator("severity")
    @classmethod
    def _severity(cls, v):
        v = v.upper()
        if v not in SEVERITIES:
            raise ValueError("severity must be INFO, WARNING or CRITICAL")
        return v

    @field_validator("ts")
    @classmethod
    def _ts(cls, v):
        v = _utc(v)
        if v > datetime.now(timezone.utc) + FUTURE_TOLERANCE:
            raise ValueError("timestamps in the future are rejected")
        return v


def create_router(alerts: AlertsAPI, ingest: IngestAPI) -> APIRouter:
    router = APIRouter()

    @router.get("/incidents")
    def list_incidents(building: str | None = Query(default=None), system_type: str | None = Query(default=None)):
        try:
            return {"incidents": alerts.list_incidents(building_code=building,
                                                       system_type=rbac.normalize_system(system_type))}
        except UnknownBuilding as exc:
            raise HTTPException(status_code=400, detail=exc.message)
        except DB_ERRORS as exc:
            raise _db_unavailable(exc)

    @router.get("/incidents/{incident_id}")
    def get_incident(incident_id: int):
        try:
            return alerts.get_incident(incident_id)
        except IncidentNotFound as exc:
            raise HTTPException(status_code=404, detail=exc.message)
        except DB_ERRORS as exc:
            raise _db_unavailable(exc)

    @router.get("/incidents/{incident_id}/evidence")
    def get_incident_evidence(incident_id: int):
        try:
            return alerts.incident_evidence(incident_id)
        except IncidentNotFound as exc:
            raise HTTPException(status_code=404, detail=exc.message)
        except DB_ERRORS as exc:
            raise _db_unavailable(exc)

    @router.post("/incidents/{incident_id}/status", tags=["Incidents"])
    def set_incident_status(incident_id: int, body: IncidentStatusIn):
        """Move an incident along open -> acknowledged -> resolved (resolved is final); its alerts follow."""
        try:
            return alerts.set_incident_status(incident_id, body.status)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc))
        except DB_ERRORS as exc:
            raise _db_unavailable(exc)

    @router.post("/alerts/{alert_id}/explain")
    def explain_alert(alert_id: int, use_llm: bool = Query(default=False)):
        try:
            return alerts.explain_alert(alert_id, use_llm=use_llm)
        except AlertNotFound as exc:
            raise HTTPException(status_code=404, detail=exc.message)
        except DB_ERRORS as exc:
            raise _db_unavailable(exc)

    @router.post("/alerts/run", tags=["Alerts"])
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

    @router.post("/events", status_code=201, tags=["Events"])
    def create_event(body: EventCreate):
        """Store one event in event_records. The next detection run (automatic every DETECT_INTERVAL s) can raise alerts from it."""
        try:
            return ingest.create_event(asset_id=body.asset_id, event_type=body.event_type, ts=body.ts,
                                       severity=body.severity, details=body.details)
        except EventInvalid as exc:
            raise HTTPException(422, exc.message)
        except EventConflict as exc:
            raise HTTPException(409, exc.message)
        except EventUnavailable:
            raise HTTPException(status_code=503, detail="Database unavailable")

    return router
