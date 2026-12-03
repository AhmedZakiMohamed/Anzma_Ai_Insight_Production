from __future__ import annotations

from datetime import date, time
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.config.reference_data import SYSTEM_CODES
from app.domain.authorization import is_authorized, permitted_systems
from app.services.analytics.canonical import execute_operational_analysis


class AnalyticsRequest(BaseModel):
    analysis: Literal["doors.after_hours", "devices.offline_frequency"]
    start_date: date
    end_date: date
    building_code: str | None = Field(default=None, min_length=1, max_length=64)
    after_local: time = time(20, 0)
    systems: list[str] | None = Field(default=None, max_length=16)


def create_router(day2_connect, db_errors=()):
    router = APIRouter(prefix="/api/v1/analytics", tags=["Analytics"])

    @router.post("/execute")
    def execute(body: AnalyticsRequest, request: Request):
        if body.end_date < body.start_date:
            raise HTTPException(422, "end_date must be on or after start_date")
        if body.after_local.tzinfo is not None:
            raise HTTPException(422, "after_local must be a timezone-free local clock time")
        principal = getattr(request.state, "principal", None)
        systems = body.systems
        if principal is not None:
            # A managed user must name one building and be allowed the requested
            # analysis before execute_operational_analysis issues its data query.
            if not body.building_code:
                raise HTTPException(403, detail={"code": "BUILDING_SCOPE_REQUIRED",
                    "message": "Select one building within your assigned access."})
            if body.analysis == "doors.after_hours":
                permission, system, category = "security.events.read", "ACCESS_CONTROL", "security"
                if systems is not None:
                    raise HTTPException(422, "systems does not apply to doors.after_hours")
                if not is_authorized(principal.grants, permission, building_code=body.building_code,
                                     system_code=system, data_category=category):
                    raise HTTPException(403, detail={"code": "ANALYSIS_SCOPE_DENIED",
                        "message": "Your role does not allow this analysis for the selected building."})
            else:
                permission, category = "operations.read", "operations"
                permitted = permitted_systems(principal.grants, permission, building_code=body.building_code,
                                               data_category=category, known_systems=SYSTEM_CODES)
                requested = tuple(dict.fromkeys(code.strip().upper() for code in systems)) if systems is not None else permitted
                if not requested or any(code not in permitted for code in requested):
                    raise HTTPException(403, detail={"code": "ANALYSIS_SCOPE_DENIED",
                        "message": "Your role does not allow this analysis for the selected building and systems."})
                systems = list(requested)
        try:
            with day2_connect() as conn:
                with conn.cursor() as cur:
                    return execute_operational_analysis(cur, body.analysis, body.start_date, body.end_date,
                        building_code=body.building_code, after_local=body.after_local, systems=systems)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        except db_errors as exc:
            raise HTTPException(503, "Analytics data is temporarily unavailable") from exc

    return router
