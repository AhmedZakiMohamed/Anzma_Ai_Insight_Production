from __future__ import annotations

from datetime import date, time
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.api.operational_response_models import AnalyticsExecuteResponse
from app.boxes.identity.api import Authorization
from app.boxes.analytics.api import AnalyticsAPI, AnalyticsAuthorizationError


class AnalyticsRequest(BaseModel):
    analysis: Literal["doors.after_hours", "devices.offline_frequency"]
    start_date: date
    end_date: date
    building_code: str | None = Field(default=None, min_length=1, max_length=64)
    after_local: time = time(20, 0)


def create_router(analytics: AnalyticsAPI, db_errors=()):
    router = APIRouter(prefix="/api/v1/analytics", tags=["Analytics"])

    @router.post("/execute", response_model=AnalyticsExecuteResponse)
    def execute(body: AnalyticsRequest, request: Request):
        if body.end_date < body.start_date:
            raise HTTPException(422, "end_date must be on or after start_date")
        if body.after_local.tzinfo is not None:
            raise HTTPException(422, "after_local must be a timezone-free local clock time")
        try:
            authz = getattr(request.state, "authorization", None)
            principal = getattr(request.state, "principal", None)
            request_systems = getattr(request.state, "rbac_systems", None)
            systems = sorted(request_systems) if request_systems is not None else None
            if systems is None and isinstance(authz, Authorization) and not authz.has_all_systems:
                systems = sorted(authz.system_codes)
            if authz is None and principal is not None:   # a signed-in caller without a decided scope is never unrestricted
                raise AnalyticsAuthorizationError("ANALYSIS_SCOPE_DENIED",
                                                  "Your role does not allow this analysis for the selected building.")
            return analytics.execute(body.analysis, body.start_date, body.end_date,
                building_code=body.building_code, after_local=body.after_local,
                systems=systems, authorization=authz)
        except AnalyticsAuthorizationError as exc:
            raise HTTPException(403, detail={"code": exc.code, "message": str(exc)}) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        except db_errors as exc:
            raise HTTPException(503, "Analytics data is temporarily unavailable") from exc

    return router
