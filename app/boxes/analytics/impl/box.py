"""The Analytics box implementation (private): the former ``AnalyticsUseCase`` plus the entry points that used to be
module functions (tool runner, evidence, answer guard), now behind one object. No behaviour of its own."""
from __future__ import annotations

import logging
from contextlib import contextmanager
from time import perf_counter
from typing import Any, Callable, Collection, Mapping

from app.boxes.analytics.impl.chat_reads import ChatReadsImpl
from app.boxes.analytics.impl.evidence import evidence
from app.boxes.analytics.impl.evidence.envelope_evidence import EnvelopeEvidenceResult, validate_envelope_evidence
from app.boxes.analytics.impl.evidence.tool_answer_guard import GuardOutcome, guard_tool_answer, run_guarded_tool
from app.boxes.analytics.impl.tool_runner import AuthContext, run_tool
from app.boxes.analytics.impl.tools.default_tools import ensure_default_tools_registered
from app.boxes.analytics.impl.tools.envelope import Envelope
from app.boxes.analytics.impl.tools.registry import ToolRegistry
from app.boxes.analytics.impl.use_case import AnalyticsUseCase
from app.boxes.db.api import ConnectionProvider

logger = logging.getLogger("anzma.analytics")
_TABLES = ("buildings", "assets", "event_records", "telemetry_records")


class AnalyticsImpl(AnalyticsUseCase):
    """``execute`` / ``equipment_health`` are inherited unchanged from the use case; ``db.connection`` is
    the connection it used to be handed as a bare callable (G-50)."""

    def __init__(self, db: ConnectionProvider, contract_version: str, registry: ToolRegistry | None = None, *, building_id=None):
        super().__init__(lambda: db.connection(), registry, building_id)   # resolved per call, so a swapped-in db is honoured
        self.db = db
        self._version = contract_version

    def _tools(self) -> ToolRegistry:
        ensure_default_tools_registered(self.registry)
        return self.registry

    def run_tool(self, name: str, args: Mapping[str, Any] | None, auth_context: AuthContext | None) -> Envelope:
        return run_tool(name, args, auth_context, registry=self._tools())

    def tool_names(self) -> list[str]:
        return self._tools().names()

    def agent_tools(self) -> list[dict[str, Any]]:
        return self._tools().agent_tools()

    def alert_evidence(self, cur, alert_id, authorized_building_codes: Collection[str] | None = None):
        return evidence.alert_evidence(cur, alert_id, authorized_building_codes)

    def incident_evidence(self, cur, incident_id, authorized_building_codes: Collection[str] | None = None):
        return evidence.incident_evidence(cur, incident_id, authorized_building_codes)

    def validate_envelope_evidence(self, cur, result, *, authorized_building_codes: Collection[str] | None = None,
                                   require_read_only: bool = True,
                                   require_row_evidence: bool = True) -> EnvelopeEvidenceResult:
        return validate_envelope_evidence(cur, result, authorized_building_codes=authorized_building_codes,
                                          require_read_only=require_read_only,
                                          require_row_evidence=require_row_evidence)

    def guard_tool_answer(self, **kwargs) -> GuardOutcome:
        return guard_tool_answer(**kwargs)

    def run_guarded_tool(self, tool_name: str, arguments: Mapping[str, Any] | None, *, cur,
                         answer_fn: Callable[[dict[str, Any]], str | None] | None = None,
                         authorized_building_codes: Collection[str] | None = None,
                         require_evidence: bool = True) -> GuardOutcome:
        return run_guarded_tool(self._tools(), tool_name, arguments, cur=cur, answer_fn=answer_fn,
                                authorized_building_codes=authorized_building_codes, require_evidence=require_evidence)

    @contextmanager
    def chat_reads(self, *, building_code=None, allowed_systems=None):
        """TRANSITIONAL ``ChatReads`` (step 16, O2): Chat's fixed reads on one cursor, bound to one scope (step 3):
        ``building_code`` (None = all) and ``allowed_systems`` (None = all). The reads are the DB box's shared ones."""
        with self.db.connection() as conn:
            with conn.cursor() as cur:
                yield ChatReadsImpl(cur, building_code, allowed_systems)

    def health(self) -> dict:
        """Never raises; plain data; the message names the failure type only. Checks the tables the tools read."""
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
                     "message": "analytics tables present" if not missing else "required tables missing"}
        except Exception as exc:
            logger.warning("analytics health check failed: %s", type(exc).__name__)
            check = {"name": "tables", "ok": False, "latency_ms": None, "message": type(exc).__name__}
        return {"box": "analytics", "status": "ok" if check["ok"] else "down", "contract_version": self._version,
                "checks": [check]}
