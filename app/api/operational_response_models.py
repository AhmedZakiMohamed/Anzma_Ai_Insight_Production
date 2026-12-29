"""Response models of the operational routers (incidents, alerts, dashboard views, freshness / liveness / data gaps, analytics execute,
chat, the public auth routes, /health and /ready): they type OpenAPI, they do not reshape anything.

The JSON the API returns must stay byte-identical to what FastAPI wrote before these models existed (a returned dict went through
``jsonable_encoder``). ``tests/unit/test_response_models_ops_characterisation.py`` pins it, and every rule below follows from it:

* ``_Out`` hands the handler's dict to pydantic after ``jsonable_encoder``, so datetimes are written the old way (``isoformat()``,
  ``+00:00``, never pydantic's ``Z``), ``Decimal`` / ``UUID`` / ``timedelta`` / ``Enum`` the old way too, and a field typed ``str`` for a
  timestamp receives the text the handler would have sent.
* ``extra="allow"``: a key the box adds later is passed through, never dropped. The key ORDER of the handler's dict is kept (the
  serializer re-applies it), so a body is not even re-ordered.
* A field is required (``x: T``) when the producer always emits the key, ``T | None`` when the value can be null. There are no
  defaults: a default would ADD a key to bodies that do not carry it (the routes never use ``exclude_unset`` / ``exclude_none``).
  A key that only some replies carry is NOT a field: it is declared in the schema only (``_optional_properties``), so OpenAPI lists it
  as optional and the body is untouched.
* Numbers that may be ``int`` or ``float`` (or a ``Decimal`` the encoder turns into one) are ``Num`` / ``NumOrNull``: ``Any`` at run
  time (pydantic must not turn ``3`` into ``3.0``) and ``number`` in OpenAPI.
* Free-form or polymorphic parts (stored evidence rows, analytics rows, chat ``result`` / ``session_state``, connector status) are
  ``dict[str, Any]`` / ``Any`` with the known keys written in the description.
* Names are prefixed per area and none equals a request model name (``IncidentStatusIn``, ``AlertCreate``, ``AnalyticsRequest``,
  ``ChatIn``, ``LoginRequest``...), because FastAPI renames both when two schemas share a name.

Handlers keep returning plain dicts or ``JSONResponse``; error paths raise ``HTTPException`` or return ``JSONResponse``, which bypass the
model (a returned ``Response`` is never validated, so the sign-in routes are typed for OpenAPI only).
"""
from __future__ import annotations

from contextvars import ContextVar
from typing import Annotated, Any

from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, WithJsonSchema, model_serializer, model_validator

_ENCODED: ContextVar[bool] = ContextVar("operational_response_models_encoded", default=False)
Timestamp = Annotated[str, WithJsonSchema({"type": "string", "format": "date-time"})]
Num = Annotated[Any, WithJsonSchema({"type": "number"})]
NumOrNull = Annotated[Any, WithJsonSchema({"anyOf": [{"type": "number"}, {"type": "null"}]})]
# stored JSON columns (alerts.evidence / explanation): an object, or null on rows that never had one
StoredObject = Annotated[Any, WithJsonSchema({"anyOf": [{"type": "object", "additionalProperties": True}, {"type": "null"}]})]


def _nullable(**schema: Any) -> dict:
    """``anyOf [schema, null]`` (the OpenAPI document of this FastAPI version does not accept ``"type": [..., "null"]``)."""
    return {"anyOf": [schema, {"type": "null"}]}


def _optional_properties(**properties: dict):
    """Schema-only optional keys: listed under ``properties`` but not in ``required``, and not fields (so never added to a body)."""
    def hook(schema: dict, model: type) -> None:
        schema.setdefault("properties", {}).update(properties)
    return ConfigDict(json_schema_extra=hook)


class _Out(BaseModel):
    model_config = ConfigDict(extra="allow")
    _order: tuple = PrivateAttr(default=())

    @model_validator(mode="wrap")
    @classmethod
    def _as_the_handler_sent_it(cls, data, handler):
        if isinstance(data, dict) and not _ENCODED.get():
            data = jsonable_encoder(data)          # once per response; the nested models below receive text and numbers already
            token = _ENCODED.set(True)
            try:
                built = handler(data)
            finally:
                _ENCODED.reset(token)
        else:
            built = handler(data)
        if isinstance(data, dict):
            built._order = tuple(data)
        return built

    @model_serializer(mode="wrap")
    def _keep_the_handlers_key_order(self, handler):
        body = handler(self)
        if not self._order:
            return body
        ordered = {key: body[key] for key in self._order if key in body}
        ordered.update({key: value for key, value in body.items() if key not in ordered})
        return ordered


# ============================================================================================ incidents
class IncidentRecommendedActionResponse(_Out):
    """A playbook action merged over the alerts of one incident (never produced by the model)."""
    id: str
    priority: int
    text: str
    alert_ids: list[int]


class IncidentSummaryResponse(_Out):
    """One ranked incident. ``severity`` is info | warning | critical and ``status`` is open | acknowledged | resolved (stored lower case)."""
    id: int
    title: str
    severity: str
    status: str
    first_ts: Timestamp
    last_ts: Timestamp
    grouping_rule: str
    location_id: int
    zone: str
    building: str
    alert_ids: list[int | None] = Field(description="Alert ids in first_ts order. The list route can return [null] for an incident "
                                                    "without alerts (an aggregate over a LEFT JOIN); the detail routes drop the null.")
    rank: int


class IncidentListResponse(_Out):
    incidents: list[IncidentSummaryResponse]


class IncidentDetailResponse(IncidentSummaryResponse):
    """GET /incidents/{id} and POST /incidents/{id}/status (the incident after the move)."""
    alert_ids: list[int]
    recommended_actions: list[IncidentRecommendedActionResponse]


class IncidentEvidenceAlertResponse(_Out):
    alert_id: int
    rule_id: str
    evidence_count: int
    events: list[dict[str, Any]] = Field(description=(
        "Stored evidence rows re-read from the fact tables, each with verified (bool) and problem (text or null). Keys of a row: "
        "source ('event' | 'telemetry'), record_id, event_id or telemetry_id, ts (ISO text), event_type, value (number or null), unit, "
        "details (object), ref ('E1'...). Hand-made alerts store none."))
    facts: dict[str, Any] = Field(description="Measured facts kept on the alert (free-form, by rule).")


class IncidentEvidenceProblemResponse(_Out):
    alert_id: int
    ref: str
    problem: str


class IncidentEvidenceResponse(_Out):
    incident_id: int
    alerts: list[IncidentEvidenceAlertResponse]
    total: int
    verified: int
    unverified: list[IncidentEvidenceProblemResponse]


# ============================================================================================ alerts
class AlertViewResponse(_Out):
    """A stored alert as the page and the live feed show it (upper-case severity / status / detection method)."""
    id: int
    rule_id: str
    detection_method: str
    severity: str
    status: str
    title: str | None
    summary: str
    first_ts: Timestamp
    last_ts: Timestamp
    detected_ts: Timestamp
    incident_id: int | None
    asset_id: int
    asset_name: str
    zone: str
    system_type: str


class AlertListResponse(_Out):
    count: int
    limit: int
    offset: int
    items: list[AlertViewResponse]


class AlertDetailResponse(AlertViewResponse):
    evidence: StoredObject = Field(description="The evidence stored with the alert: thresholds, facts, event_count, events[], source.")
    explanation: StoredObject = Field(description="The last stored explanation (the POST /alerts/{id}/explain body), or null.")
    explanation_source: str | None


class AlertExplainValidationResponse(_Out):
    status: str
    scope: str
    checks_run: list[str]
    errors: list[str]
    attempts: int


class AlertExplainReferencesResponse(_Out):
    assets: list[int]
    incidents: list[int]


class AlertExplainProblemResponse(_Out):
    alert_id: int
    ref: str
    problem: str


class AlertExplainVerificationResponse(_Out):
    checked: int
    verified: int
    unverified: int
    problems: list[AlertExplainProblemResponse]


class AlertExplainResponse(_Out):
    """Grounding-checked explanation of one stored alert. The shape is the same whether the explanation is grounded, refused (an evidence
    row no longer verifies) or empty (no stored evidence): the outcome is in ``validation.status`` and ``data_sufficiency``."""
    answer: str
    language: str
    tool_used: str
    model_used: str | None
    ai_source: str
    data_sufficiency: str
    window: dict[str, Any] | None
    evidence: list[dict[str, Any]] = Field(description="The verified evidence rows (same keys as the incident evidence events).")
    references: AlertExplainReferencesResponse
    validation: AlertExplainValidationResponse
    limitations: list[str]
    recommendations: list[dict[str, Any]] = Field(description=(
        "Playbook recommendations: recommendation_id, action_id, priority, text, status, approver, approval_reference, basis[], "
        "playbook, rule_id, alert_id, evidence_refs[], derived_by ('PLAYBOOK')."))
    probable_causes: list[dict[str, Any]] = Field(description="Playbook causes the facts support: id, text, supported_by[].")
    evidence_verification: AlertExplainVerificationResponse | None


class AlertDetectWindowResponse(_Out):
    from_: Timestamp = Field(alias="from")
    to: Timestamp


class AlertDetectResponse(_Out):
    """POST /alerts/run: what the rule run found. ``as_of`` / ``window`` are null while the database holds no telemetry or events."""
    as_of: Timestamp | None
    window: AlertDetectWindowResponse | None
    detected: int
    new_alerts: int
    incidents_created: int
    alerts_attached: int
    limitations: list[str]


# ============================================================================================ dashboard views
class DashboardViewSystemOptionResponse(_Out):
    code: str
    assets: int | None = Field(description="null for a scoped caller: a global count could reveal assets outside their scope.")


class DashboardViewBuildingOptionResponse(_Out):
    building_id: int
    building_code: str
    name: str


class DashboardViewFiltersResponse(_Out):
    systems: list[DashboardViewSystemOptionResponse]
    buildings: list[DashboardViewBuildingOptionResponse]
    data_start: str | None = Field(description="null for a scoped caller.")
    data_end_exclusive: str | None = Field(description="null for a scoped caller.")


class DashboardViewSummaryFiltersResponse(_Out):
    system_type: str | None
    building_id: int | None
    start_time: str | None
    end_time_exclusive: str | None
    data_start: str | None
    data_end_exclusive: str | None


class DashboardViewKpiResponse(_Out):
    value: NumOrNull
    unit: str


class DashboardViewStatusCountsResponse(_Out):
    normal: int
    warning: int
    critical: int
    no_data: int
    unknown: int


class DashboardViewHealthyKpiResponse(DashboardViewKpiResponse):
    status_counts: DashboardViewStatusCountsResponse


class DashboardViewHeartbeatKpiResponse(DashboardViewKpiResponse):
    received: Num
    expected: Num


class DashboardViewSummaryKpisResponse(_Out):
    monitored_assets: DashboardViewKpiResponse
    healthy_assets_pct: DashboardViewHealthyKpiResponse
    alerts_raised: DashboardViewKpiResponse
    critical_alerts: DashboardViewKpiResponse
    alert_rate_per_hour: DashboardViewKpiResponse
    avg_zone_temp: DashboardViewKpiResponse
    avg_packet_loss: DashboardViewKpiResponse
    heartbeat_compliance: DashboardViewHeartbeatKpiResponse


class DashboardViewSummaryResponse(_Out):
    filters: DashboardViewSummaryFiltersResponse
    kpis: DashboardViewSummaryKpisResponse


class DashboardViewWindowResponse(_Out):
    from_: str = Field(alias="from")
    to: str
    hours: int


class DashboardViewOverviewWindowResponse(DashboardViewWindowResponse):
    as_of: str
    reference: str


class DashboardViewSystemTileResponse(_Out):
    type: str
    status: str
    assets: int
    ok: int
    warning: int
    critical: int
    no_data: int
    unknown: int


class DashboardViewKpiCardResponse(_Out):
    key: str
    label: str
    value: NumOrNull
    unit: str | None
    definition: str
    sub: str | None


class DashboardViewIncidentBarResponse(_Out):
    asset_id: int
    asset_name: str
    system_type: str
    resolved: int
    warning: int
    critical: int
    info: int


class DashboardViewOverviewResponse(_Out):
    window: DashboardViewOverviewWindowResponse | None   # null while the database holds no telemetry or events
    systems: list[DashboardViewSystemTileResponse]
    kpis: list[DashboardViewKpiCardResponse]
    incident_bars: list[DashboardViewIncidentBarResponse]


class DashboardViewTopAssetsResponse(_Out):
    labels: list[str]
    values: list[int]


class DashboardViewTrendsResponse(_Out):
    window: DashboardViewWindowResponse | None
    bucket_minutes: int
    buckets: list[Timestamp]
    events_by_system: dict[str, list[int]] = Field(description="Event counts per bucket, keyed by the page's system name (HVAC, NETWORK...).")
    hvac_avg_temp: list[NumOrNull]
    bandwidth_avg: list[NumOrNull]
    bandwidth_peak: list[NumOrNull]
    bandwidth_unit: str
    access_granted: list[NumOrNull] | None = Field(description="null while no access_granted event type is stored; the page hides the chart.")
    access_denied: list[int] | None = Field(description="null when the caller's scope has no access-control system.")
    top_assets: DashboardViewTopAssetsResponse


class DashboardViewEquipmentItemResponse(_Out):
    asset_id: int
    name: str
    system_type: str
    building: str
    floor: int
    zone: str
    status: str
    reason: str | None
    events: int
    faults: int
    warnings: int
    criticals: int
    active_criticals: int
    last_seen: Timestamp | None


class DashboardViewEquipmentHealthResponse(_Out):
    window: DashboardViewWindowResponse | None
    items: list[DashboardViewEquipmentItemResponse]


# ============================================================================================ freshness, liveness, data gaps
class FreshnessOpenGapResponse(_Out):
    gap_start: Timestamp
    detected_at: Timestamp | None
    expected_interval_seconds: int | None
    opened_in_work_hours: bool | None
    cause: str | None


class FreshnessItemResponse(_Out):
    building_code: str | None
    source_code: str | None
    asset_code: str
    record_kind: str
    metric_code: str | None
    event_type: str | None
    freshness: str
    last_observed_at: Timestamp | None
    last_received_at: Timestamp | None
    age_seconds: int | None
    expected_interval_seconds: int | None
    evaluated_at: Timestamp
    open_gap: FreshnessOpenGapResponse | None


class FreshnessStateCountsResponse(_Out):
    FRESH: int
    MISSING: int
    STALE: int
    UNKNOWN: int


class FreshnessResponse(_Out):
    evaluated_at: Timestamp | None
    evaluation_age_seconds: int | None
    snapshot_stale: bool
    state_counts: FreshnessStateCountsResponse
    limit: int
    offset: int
    total: int
    next_offset: int | None
    items: list[FreshnessItemResponse]


class LivenessItemResponse(_Out):
    building_code: str
    source_code: str
    state: str
    reason_code: str | None
    reason_message: str | None
    evaluated_at: Timestamp
    last_received_at: Timestamp | None
    age_seconds: int | None
    expected_interval_seconds: int | None
    active_series_count: int
    stale_series_count: int
    missing_series_count: int
    mass_stale: bool
    last_success_at: Timestamp | None
    last_error_at: Timestamp | None
    last_error: str | None = Field(description="Cut to 500 characters; last_error_truncated says so.")
    last_error_truncated: bool
    connector_status: Any = Field(description=(
        "Diagnostics the connector reported (any JSON value, normally an object). null when there is none, or when it was unreadable or "
        "over 8 KiB: then connector_status_omitted is true."))
    connector_status_omitted: bool


class LivenessResponse(_Out):
    evaluated_at: Timestamp | None
    evaluation_age_seconds: int | None
    snapshot_stale: bool
    limit: int
    offset: int
    total: int
    next_offset: int | None
    items: list[LivenessItemResponse]


class DataGapCauseChangeResponse(_Out):
    old_cause: str | None
    new_cause: str
    changed_at: Timestamp


class DataGapItemResponse(_Out):
    building_code: str
    source_code: str | None
    asset_code: str
    record_kind: str
    metric_code: str | None
    event_type: str | None
    gap_start: Timestamp
    gap_end: Timestamp | None
    detected_at: Timestamp
    expected_interval_seconds: int | None
    opened_in_work_hours: bool | None
    cause: str
    cause_updated_at: Timestamp | None
    closed_by: str | None
    closed_at: Timestamp | None
    last_evaluated_at: Timestamp | None
    cause_history: list[DataGapCauseChangeResponse]


class DataGapsResponse(_Out):
    status: str
    limit: int
    offset: int
    total: int
    next_offset: int | None
    items: list[DataGapItemResponse]


# ============================================================================================ analytics execute
class AnalyticsParametersResponse(_Out):
    model_config = _optional_properties(
        after_local={"type": "string", "description": "doors.after_hours only: the local clock time, HH:MM."},
        systems={"type": "array", "items": {"type": "string"}, "description": "devices.offline_frequency only, when systems were given."})
    start_date: str
    end_date: str
    building_code: str | None


class AnalyticsColumnResponse(_Out):
    key: str
    type: str = Field(description="string | integer | datetime | array")


class AnalyticsEvidenceRefResponse(_Out):
    """Pointer to one stored fact behind a row."""
    model_config = _optional_properties(
        observed_at={"type": "string", "format": "date-time"}, event_type={"type": "string"}, metric_code={"type": "string"},
        value={"type": "number"}, unit={"type": "string"}, quality={"type": "string"},
        event_id={"anyOf": [{"type": "integer"}, {"type": "string"}], "description": "Rows of the legacy result: the Core event id."},
        source_event_id={"anyOf": [{"type": "string"}, {"type": "null"}]}, source_code={"anyOf": [{"type": "string"}, {"type": "null"}]})
    kind: str
    id: str


class AnalyticsRowResponse(_Out):
    """One result row. The columns depend on the analysis: ``columns`` of the result names them. Known keys:
    doors.after_hours (one row per physical opening): building, door, location, observed_at_utc, observed_at_local (no offset), timezone;
    devices.offline_frequency (one row per device with a new outage): device, offline_incidents. ``canonical_values`` is the full
    canonical per-asset record the row was derived from (free-form, by analysis)."""
    model_config = _optional_properties(
        building=_nullable(type="string"), door=_nullable(type="string"), location=_nullable(type="string"),
        observed_at_utc=_nullable(type="string", format="date-time"), observed_at_local=_nullable(type="string"),
        timezone=_nullable(type="string"), device=_nullable(type="string"), offline_incidents={"type": "integer"})
    building_code: str | None
    asset_code: str | None
    evidence_refs: list[AnalyticsEvidenceRefResponse]
    canonical_values: dict[str, Any]


class AnalyticsLimitationDetailResponse(_Out):
    model_config = _optional_properties(details={"type": "object", "additionalProperties": True})
    code: str
    message: str


class AnalyticsExecuteResponse(_Out):
    """The result envelope of POST /api/v1/analytics/execute (also the ``result`` of a chat answer). ``complete`` is true only when
    ``status`` is COMPLETE and null otherwise (null means unknown, never false); ``canonical_complete`` is the strict boolean."""
    result_id: str
    tool: str
    parameters: AnalyticsParametersResponse
    generated_at: Timestamp
    data_as_of: Timestamp | None
    source_ids: list[str]
    canonical_source_ids: list[str]
    trace_id: str
    query_version: str
    canonical_query_version: str
    canonical_result_ids: list[str]
    status: str = Field(description="COMPLETE | PARTIAL | UNSUPPORTED | CANNOT_COMPUTE")
    complete: bool | None
    canonical_complete: bool
    completeness: str = Field(description="COMPLETE | UNKNOWN")
    quality: str | None
    truncated: bool
    columns: list[AnalyticsColumnResponse]
    canonical_columns: list[str]
    rows: list[AnalyticsRowResponse]
    total_rows: int
    limitations: list[str]
    limitation_codes: list[str]
    limitation_details: list[AnalyticsLimitationDetailResponse]


# ============================================================================================ chat
class ChatQuestionsResponse(_Out):
    questions: list[str]
    extra: list[Any]
    intents: list[str]


class ChatGroundingResponse(_Out):
    model_config = _optional_properties(mode={"type": "string", "description":
        "Conversation chat only (CHAT_MODE=conversation): verified | general | clarification | fallback"})
    passed: bool


class ChatSourceResponse(_Out):
    ref: str
    text: str


class ChatWindowResponse(_Out):
    hours: int


class ChatAnswerResponse(_Out):
    """One chat answer. The seven fields below are in every answer; the keys a path adds are optional (not fields, so a body carries only its
    own): count, severity, open_only, metric, value, ts, asset_name, threshold, alert_id, session_state (the context the widget sends back
    in the next request), and, on the analytics path, result (the POST /api/v1/analytics/execute envelope, rows capped at 200 in chat),
    limitations, data_as_of and tool_routing (MODEL_TOOL | DETERMINISTIC_FALLBACK | MODEL_CONVERSATION)."""
    model_config = _optional_properties(
        count={"type": "integer"}, severity=_nullable(type="string"), open_only={"type": "boolean"}, metric={"type": "string"},
        value={"type": "number"}, ts={"type": "string"}, asset_name={"type": "string"}, threshold={"type": "number"},
        alert_id={"type": "integer"},
        session_state={"type": "object", "additionalProperties": True,
                       "description": "last_assets (list of names), last_alert_id (int or null), last_incident_id (int) or last_ticket_id (int)."},
        result={"type": "object", "additionalProperties": True, "description": "Same shape as the POST /api/v1/analytics/execute body."},
        request_draft={"type": "object", "additionalProperties": True,
                       "description": "Values to pre-fill the request ticket form (title, building_id, system_type_code, equipment, "
                                      "priority, team_id, notes). Nothing is saved: the user submits the form through POST /tickets."},
        limitations={"type": "array", "items": {"type": "string"}},
        data_as_of=_nullable(type="string", format="date-time"), tool_routing={"type": "string"})
    answer: str
    language: str = Field(description="en | ar")
    source: str = Field(description="DATABASE | FALLBACK | RULES | DETERMINISTIC_ANALYTICS | ASSISTANT (conversation chat, no data read)")
    grounding: ChatGroundingResponse
    sources: list[ChatSourceResponse]
    data_sufficient: bool
    window: ChatWindowResponse | None


# ============================================================================================ public auth routes, health, ready
class AuthLoginUserResponse(_Out):
    user_id: int
    email: str
    display_name: str | None


class AuthLoginResponse(_Out):
    """POST /auth/login. The session token is only in the Set-Cookie header (HttpOnly), never in the body."""
    status: str = Field(description="authenticated")
    user: AuthLoginUserResponse
    expires_at: Timestamp


class AuthStatusResponse(_Out):
    """POST /auth/session (authenticated), /auth/logout (logged_out), /auth/accept-invite and /auth/reset-password (completed), /auth/change-password (changed)."""
    status: str


class AuthForgotPasswordResponse(_Out):
    """Always the same answer, whether or not an account exists."""
    status: str = Field(description="accepted")
    message: str


class HealthResponse(_Out):
    status: str = Field(description="ok")


class ReadyResponse(_Out):
    status: str = Field(description="ready | not_ready")
    database: str = Field(description="up | down")
