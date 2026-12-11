"""The Alerts & Incidents box implementation (private). The flows are the former handlers of ``app/main.py`` (incidents,
detection, explanation, ``POST /alerts``, the live-alert loop and delivery), moved with their SQL calls and commit points
unchanged; the stored-alert and freshness reads call the DB box api (``database_api`` is its import alias)."""
from __future__ import annotations

import asyncio
import logging
from time import perf_counter

from app.boxes.alerts.api import LiveSink
from app.boxes.alerts.errors import AlertNotFound, IncidentNotFound, UnknownBuilding, UnknownRule
from app.boxes.alerts.impl import alert_config as cfg
from app.boxes.alerts.impl import asset_state, freshness, pipeline
from app.boxes.alerts.impl import incident_engine as inc
from app.boxes.alerts.impl.alert_view import alert_view
from app.boxes.analytics.api import AnalyticsAPI
from app.boxes.config.api import LoopSettings
from app.boxes.db.api import ConnectionProvider
from app.boxes.model.api import ModelAPI
from app.boxes.db import api as database_api

logger = logging.getLogger("anzma.alerts")
_TABLES = ("alerts", "incidents")


class AlertsImpl:
    def __init__(self, db: ConnectionProvider, model: ModelAPI, analytics: AnalyticsAPI, loops: LoopSettings,
                 contract_version: str):
        self.db = db
        self.model = model
        self.analytics = analytics
        self._detect_interval = loops.detect_interval       # seconds between automatic detection runs
        self._poll_interval = loops.alert_poll_interval     # seconds between checks for new alerts
        self._version = contract_version
        self._task: asyncio.Task | None = None

    # ---- detection and explanations
    def detect(self, hours=None):
        with self.db.connection() as conn:
            with conn.cursor() as cur:
                result = pipeline.detect(cur, hours=hours)
                conn.commit()
                return result

    def explain_alert(self, alert_id, *, use_llm=True, persist=True):
        with self.db.connection() as conn:
            with conn.cursor() as cur:
                if pipeline.find_alert(cur, alert_id) is None:
                    raise AlertNotFound("Alert not found")
                result = pipeline.explain_alert(cur, alert_id, use_llm=use_llm, persist=persist,
                                                provider=self.model, analytics=self.analytics)
                conn.commit()
                return result

    def explain_incident(self, incident_id, *, use_llm=True):
        with self.db.connection() as conn:
            with conn.cursor() as cur:
                result = pipeline.explain_incident(cur, incident_id, use_llm, provider=self.model,
                                                   analytics=self.analytics)
                conn.commit()
                return result

    # ---- incidents
    def list_incidents(self, *, status=None, severity=None, building_code=None, system_type=None):
        with self.db.connection() as conn:
            with conn.cursor() as cur:
                if building_code not in (None, ""):
                    cur.execute("SELECT 1 FROM buildings WHERE building_code=%s", (building_code,))
                    if cur.fetchone() is None:
                        raise UnknownBuilding(f"Unknown building_code: {building_code}.")
                return inc.list_incidents(cur, status=status, severity=severity, building_code=building_code,
                                          system_type=system_type)

    def get_incident(self, incident_id):
        with self.db.connection() as conn:
            with conn.cursor() as cur:
                return self._incident(cur, incident_id)

    def incident_evidence(self, incident_id):
        with self.db.connection() as conn:
            with conn.cursor() as cur:
                self._incident(cur, incident_id)
                return self.analytics.incident_evidence(cur, incident_id)

    def set_incident_status(self, incident_id, status):
        with self.db.connection() as conn:
            with conn.cursor() as cur:
                inc.set_status(cur, incident_id, status)
                conn.commit()
                return inc.get_incident(cur, incident_id)

    @staticmethod
    def _incident(cur, incident_id):
        incident = inc.get_incident(cur, incident_id)
        if incident is None:
            raise IncidentNotFound("Incident not found")
        return incident

    # ---- manual alert
    def create_alert(self, *, rule_id, asset_id, severity, summary, title, first_ts, last_ts, facts):
        if rule_id not in cfg.RULES:      # before any connection, as the handler did
            raise UnknownRule(f"Unknown rule_id. Allowed: {', '.join(sorted(cfg.RULES))}.")
        with self.db.connection() as conn:
            with conn.cursor() as cur:
                new_id = pipeline.create_alert(cur, rule_id=rule_id, asset_id=asset_id, severity=severity,
                                               summary=summary, title=title, first_ts=first_ts, last_ts=last_ts,
                                               facts=facts)
                conn.commit()
                return pipeline.find_alert(cur, new_id)

    # ---- stored-alert reads
    def alert_page(self, limit, offset, severity=None, system_code=None, status=None, building_code=None):
        return database_api.get_alert_page(limit, offset, severity, system_code, status, building_code)

    def alert_detail(self, alert_id):
        return database_api.get_alert_detail(alert_id)

    def alerts_after(self, after_id, limit=None):
        if limit is None:
            return database_api.get_alerts_after(after_id)
        return database_api.get_alerts_after(after_id, limit)

    def latest_alert_cursor(self):
        return database_api.get_latest_alert_cursor()

    def alert_scope_map(self, alert_ids):
        return database_api.get_alert_scope_map(alert_ids)

    # ---- freshness views
    def freshness_page(self, building_code, source_code, asset_code, metric_code, state, limit, offset,
                       validate_building=False, system_type_code=None):
        return database_api.get_freshness_page(building_code, source_code, asset_code, metric_code, state, limit,
                                               offset, validate_building, system_type_code)

    def source_liveness_page(self, building_code, source_code, state, limit, offset, validate_building=False):
        return database_api.get_source_liveness_page(building_code, source_code, state, limit, offset,
                                                     validate_building)

    def data_gap_page(self, building_code, source_code, asset_code, cause, since, status, limit, offset,
                      validate_building=False, system_type_code=None):
        return database_api.get_data_gap_page(building_code, source_code, asset_code, cause, since, status, limit,
                                              offset, validate_building, system_type_code)

    # ---- jobs
    def run_freshness(self, conn, now, batch_size=freshness.PAGE_SIZE):
        return freshness.run_once(conn, now, batch_size)

    def run_asset_state(self, conn, evaluated_at):
        return asset_state.run_once(conn, evaluated_at)

    # ---- live feed
    async def deliver(self, alerts: list[dict], scopes: dict[int, dict], sink: LiveSink) -> int | None:
        """Deliver each alert only to authenticated user sockets authorized for its stored asset."""
        last_id = None
        for alert in alerts:
            alert_id = alert["id"]
            scope = scopes.get(alert_id)
            if scope is None:
                logger.warning("Socket.IO skipped alert without resolvable asset scope: alert_id=%s", alert_id)
                last_id = alert_id if last_id is None else max(last_id, alert_id)
                continue
            for sid, principal in list(sink.sockets.items()):
                decision = await asyncio.to_thread(sink.decide, principal, scope["building_id"], scope["system_code"])
                if decision == "allow":
                    await sink.send(sid, alert)
                elif decision == "revoke":
                    sink.sockets.pop(sid, None)
                    await sink.revoke(sid)
            last_id = alert_id if last_id is None else max(last_id, alert_id)
        return last_id

    def _new_alerts(self, last_id):
        return [alert_view(row) for row in self.alerts_after(last_id)]

    async def _feed(self, sink: LiveSink) -> None:
        """Detect periodically and push every newly stored alert to the connected pages ("new_alert")."""
        last_id, since_detect = None, self._detect_interval
        while True:
            try:
                if last_id is None:
                    last_id = await asyncio.to_thread(self.latest_alert_cursor)
                if since_detect >= self._detect_interval:
                    await asyncio.to_thread(self.detect)
                    since_detect = 0
                alerts = await asyncio.to_thread(self._new_alerts, last_id)
                scopes = await asyncio.to_thread(self.alert_scope_map, [alert["id"] for alert in alerts])
                emitted_through = await self.deliver(alerts, scopes, sink)
                if emitted_through is not None:
                    last_id = max(last_id, emitted_through)
            except Exception as exc:                  # keep the loop alive while the database is down or starting
                logger.warning("alert loop: %s", type(exc).__name__)
            await asyncio.sleep(self._poll_interval)
            since_detect += self._poll_interval

    def start_feed(self, sink: LiveSink) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._feed(sink))

    def stop_feed(self) -> None:
        if self._task is not None:
            self._task.cancel()
            self._task = None

    def health(self) -> dict:
        """Never raises; plain data; the message names the failure type only. Checks the tables the box reads."""
        start = perf_counter()
        try:
            conn = self.db.connection(connect_timeout=2)
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT " + ", ".join(f"to_regclass('public.{t}') AS {t}" for t in _TABLES))
                    row = cur.fetchone()
                missing = [t for t in _TABLES if row[t] is None]
            finally:
                conn.close()
            check = {"name": "tables", "ok": not missing, "latency_ms": round((perf_counter() - start) * 1000, 1),
                     "message": "alert tables present" if not missing else "tables missing: " + ", ".join(missing)}
        except Exception as exc:
            logger.warning("alerts health check failed: %s", type(exc).__name__)
            check = {"name": "tables", "ok": False, "latency_ms": None, "message": type(exc).__name__}
        return {"box": "alerts", "status": "ok" if check["ok"] else "down", "contract_version": self._version,
                "checks": [check]}
