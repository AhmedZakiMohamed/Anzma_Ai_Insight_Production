"""Cursor-based replay for the existing persisted alert stream."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from app.boxes.alerts.api import AlertsAPI, alert_view
from app.boxes.db.api import DbUnavailable


def create_router(alerts: AlertsAPI):
    router = APIRouter(prefix="/api/v1/alerts", tags=["Alert stream"])

    @router.get("/stream/latest", summary="Get the current alert replay watermark")
    def latest_alert_cursor():
        try:
            latest_event_id = alerts.latest_alert_cursor()
        except DbUnavailable as exc:
            raise HTTPException(503, "Alert stream is temporarily unavailable") from exc
        return {"latest_event_id": latest_event_id}

    @router.get("/stream", summary="Backfill persisted alerts after an event ID")
    def replay_alerts(after_id: int = Query(0, ge=0), limit: int = Query(200, ge=1, le=500)):
        """Return alerts oldest-first so a client can resume from its last stored alert ID."""
        try:
            rows = alerts.alerts_after(after_id, limit + 1)
        except DbUnavailable as exc:
            raise HTTPException(503, "Alert stream is temporarily unavailable") from exc

        has_more = len(rows) > limit
        items = [alert_view(row) for row in rows[:limit]]
        next_after_id = items[-1]["id"] if items else after_id
        return {"items": items, "after_id": after_id, "next_after_id": next_after_id,
                "has_more": has_more}

    return router
