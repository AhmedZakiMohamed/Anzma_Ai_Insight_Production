from __future__ import annotations

from datetime import date, time
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.services.analytics.use_case import AnalyticsAuthorizationError, AnalyticsUseCase


class AnalyticsRequest(BaseModel):
    analysis: Literal["doors.after_hours", "devices.offline_frequency"]
    start_date: date
    end_date: date
    building_code: str | None = Field(default=None, min_length=1, max_length=64)
    after_local: time = time(20, 0)
    systems: list[str] | None = Field(default=None, max_length=16)


def create_router(day2_connect, db_errors=(), analytics_use_case: AnalyticsUseCase | None = None):
    router = APIRouter(prefix="/api/v1/analytics", tags=["Analytics"])
    use_case = analytics_use_case or AnalyticsUseCase(day2_connect)

    @router.post("/execute")
    def execute(body: AnalyticsRequest, request: Request):
        if body.end_date < body.start_date:
            raise HTTPException(422, "end_date must be on or after start_date")
        if body.after_local.tzinfo is not None:
            raise HTTPException(422, "after_local must be a timezone-free local clock time")
        principal = getattr(request.state, "principal", None)
        try:
            return use_case.execute(body.analysis, body.start_date, body.end_date,
                                    building_code=body.building_code, after_local=body.after_local,
                                    systems=body.systems, principal=principal)
        except AnalyticsAuthorizationError as exc:
            raise HTTPException(403, detail={"code": exc.code, "message": str(exc)}) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        except db_errors as exc:
            raise HTTPException(503, "Analytics data is temporarily unavailable") from exc

    return router
