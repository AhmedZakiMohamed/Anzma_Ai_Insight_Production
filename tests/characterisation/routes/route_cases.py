"""The case table of the route characterisation (step 4): every non-chat HTTP route of the Core API.

Each case = (route key, label, user, method, url, expected status, request kwargs). `url` and kwargs may be callables
of the seeded context. Order matters: reads first, then the writes that change state, the user deletion last.
Excluded on purpose (see EXCLUDED): the chat routes (step 5), the framework docs routes and the /static mount.
POST /ask was removed in step 6 (R3-5); tests/characterisation/chat/test_chat_step6_flips.py records its responses now.
"""
from __future__ import annotations

from collections import namedtuple
from datetime import datetime, timedelta, timezone

Case = namedtuple("Case", "key label user method url status kwargs")
EXCLUDED = {  # route key -> why there is no case
    "POST /chat": "chat path, step 5",
    "GET /chat/questions": "chat path, step 5",
}
# Routes that need no credentials: the automatic "no credentials -> 401" test skips them.
PUBLIC = {"GET /", "GET /dashboard", "GET /health", "GET /ready", "GET /reset-password", "GET /accept-invitation",
          "GET /accept-invite", "POST /auth/accept-invite", "POST /auth/reset-password",
          "POST /auth/forgot-password", "POST /auth/login", "POST /auth/logout"}

MAIN, HVAC = "MAIN-TOWER", "HVAC"
ANNEX = "DATA-CENTER-ANNEX"   # the restricted user is scoped to the annex HVAC: that is where the seeded HVAC alerts are
SCOPED = {"params": {"building": ANNEX, "system_type": HVAC}}
FIXED_TS = "2025-06-01T08:00:00Z"   # far past on purpose: echoed back unchanged, never "recent" (see char_helpers)
BATCH_ID = "4f1c1f0e-3b0a-4a54-9f55-0d6a5f0a7c11"


def facts(c):
    """Seeded ids the cases need; computed once per run from the database."""
    if hasattr(c, "alert_ok"):
        return c
    scope = ("FROM alerts al JOIN assets a USING(asset_id) JOIN system_types st USING(system_type_id) "
             "JOIN locations l USING(location_id) WHERE ")
    inside = "l.building_id=(SELECT building_id FROM buildings WHERE building_code='DATA-CENTER-ANNEX') AND st.code='HVAC'"
    c.alert_ok = c.q(f"SELECT al.alert_id AS i {scope} {inside} ORDER BY al.alert_id LIMIT 1")["i"]
    c.alert_foreign = c.q(f"SELECT al.alert_id AS i {scope} NOT ({inside}) ORDER BY al.alert_id LIMIT 1")["i"]
    c.incident_ok = c.q(f"""SELECT i.incident_id AS i FROM incidents i JOIN locations il USING(location_id)
        WHERE il.building_id=(SELECT building_id FROM buildings WHERE building_code='DATA-CENTER-ANNEX')
          AND EXISTS (SELECT 1 FROM alerts x WHERE x.incident_id=i.incident_id)
          AND NOT EXISTS (SELECT 1 {scope} al.incident_id=i.incident_id AND NOT ({inside}))
        ORDER BY i.incident_id LIMIT 1""")["i"]
    c.incident_foreign = c.q("SELECT incident_id AS i FROM incidents WHERE incident_id<>%s ORDER BY incident_id DESC LIMIT 1",
                             c.incident_ok)["i"]
    c.incident_other = c.q("SELECT incident_id AS i FROM incidents WHERE incident_id NOT IN (%s,%s) ORDER BY incident_id LIMIT 1",
                           c.incident_ok, c.incident_foreign)["i"]
    return c


def _batch(c, records, batch_id=BATCH_ID):
    return {"json": {"contract_version": "1.0", "batch_id": batch_id, "sent_at": "2025-06-01T09:00:00Z",
                     "source": {"source_code": c.source_code, "connector": {"name": "characterisation", "version": "1"}},
                     "building_code": MAIN, "records": records}}


def _telemetry(c, value):
    # Ingestion refuses data older than 90 days, so the timestamp is 3 days ago (normalised as "recent"), fixed per run.
    if not hasattr(c, "observed_at"):
        c.observed_at = (datetime.now(timezone.utc) - timedelta(days=3)).replace(second=7, microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"record_type": "telemetry", "asset": {"asset_code": "HVAC-AHU-01"}, "observed_at": c.observed_at,
            "metric_code": "temperature", "value": value, "unit": "C"}


def _analytics(**over):
    return {"json": {"analysis": "doors.after_hours", "start_date": "2025-06-01", "end_date": "2025-06-30",
                     "building_code": MAIN, **over}}


LAYOUT = {"version": 1, "theme": "dark", "widgets": [{"widget_id": "overview", "x": 0, "y": 0, "w": 6, "h": 4}]}
DASH = "/api/v1/dashboard/dashboards"
CONNS = "/api/v1/bms-connections"
NO_CONN = f"{CONNS}/00000000-0000-4000-8000-000000000000"
ADMIN_MAIL, RESTRICTED_MAIL = "char-admin@example.test", "char-restricted@example.test"


def _nth(c, email, n):
    """Id of the n-th (oldest first) dashboard of a seeded user; ids are chosen by the database, so cases look them up."""
    row = c.q("""SELECT d.dashboard_id AS i FROM dashboards d JOIN users u ON u.user_id=d.owner_user_id
                  WHERE u.email=%s ORDER BY d.dashboard_id OFFSET %s LIMIT 1""", email, n)
    return row["i"] if row else 999999   # the no-credentials checks run after the user was deleted: any id answers 401
ALERT = {"rule_id": "HVAC_HIGH_TEMP", "asset_id": 1, "severity": "warning", "summary": "characterisation alert",
         "first_ts": FIXED_TS}
EVENT = {"asset_id": 1, "event_type": "hvac_fault", "ts": FIXED_TS, "severity": "warning"}
CONNECTION = {"connector_id": "reference-rest", "endpoint_url": "https://not-approved.example.test", "bearer_token": "x"}


def U(c, i):
    return f"/admin/users/{i}"


def _team(c):
    """A new team whose authority the login user does not hold yet, so the grant and its revocation both run."""
    return {"json": {"name": "Char Mechanical", "role_id": c.q("SELECT role_id FROM roles WHERE name='Maintenance'")["role_id"],
                     "urgent_hours": 4, "normal_hours": 24, "low_hours": 72, "members": [c.login_id], "leader_user_id": c.login_id,
                     "on_duty_user_id": c.login_id,
                     "rules": [{"building_code": ANNEX, "system_type_code": HVAC, "min_severity": "warning"}]}}


def _team_url(c):
    row = c.q("SELECT team_id AS i FROM teams")   # none left by the no-credentials check, which never reaches the handler
    return f"/teams/{row['i'] if row else 1}"


def _admin_id(c):
    return c.q("SELECT user_id AS i FROM users WHERE email=%s", ADMIN_MAIL)["i"]


def _ticket_team(c):
    """The admin leads and is on duty, so one actor can walk a ticket through every action."""
    body = _team(c)["json"]
    me = _admin_id(c)
    return {"json": {**body, "name": "Char Tickets", "members": [me], "leader_user_id": me, "on_duty_user_id": me}}


def _request(c):
    team = c.q("SELECT team_id AS i FROM teams WHERE name='Char Tickets'")
    return {"json": {"title": "Char upgrade", "building_id": c.q("SELECT building_id AS i FROM buildings WHERE building_code=%s",
                                                                 ANNEX)["i"],
                     "system_type_code": HVAC, "equipment": "CRAC 1", "priority": "normal",
                     "team_id": team["i"] if team else 1, "notes": "characterisation"}}


def _ticket_url(suffix=""):
    def url(c):
        row = c.q("SELECT ticket_id AS i FROM tickets")   # none for the no-credentials check, which never reaches the handler
        return f"/tickets/{row['i'] if row else 1}{suffix}"
    return url


def _access(c):
    return {"json": {"role_ids": [c.q("SELECT role_id FROM roles WHERE name='Operation'")["role_id"]],
                     "personal": {"permission_codes": [], "scopes": []}}}


CASES = [
    # --- pages and public routes
    Case("GET /", "public", None, "GET", "/", 200, {}),
    Case("GET /dashboard", "public", None, "GET", "/dashboard", 200, {}),
    Case("GET /setup", "admin", "admin", "GET", "/setup", 200, {}),
    Case("GET /setup", "forbidden-no-permission", "restricted", "GET", "/setup", 403, {}),
    Case("GET /health", "public", None, "GET", "/health", 200, {}),
    Case("GET /ready", "public", None, "GET", "/ready", 200, {}),
    Case("GET /reset-password", "public", None, "GET", "/reset-password", 200, {}),
    Case("GET /accept-invitation", "public", None, "GET", "/accept-invitation", 200, {}),
    Case("GET /accept-invite", "public", None, "GET", "/accept-invite", 200, {}),
    # --- auth
    Case("POST /auth/login", "success", None, "POST", "/auth/login", 200,
         {"json": {"email": "char-login@example.test", "password": "Char-login-password-1"}}),
    Case("POST /auth/login", "wrong-password", None, "POST", "/auth/login", 401,
         {"json": {"email": "char-login@example.test", "password": "not-the-password"}}),
    Case("POST /auth/login", "empty-body", None, "POST", "/auth/login", 401, {"json": {}}),
    Case("GET /auth/me", "admin", "admin", "GET", "/auth/me", 200, {}),
    Case("GET /auth/me", "restricted", "restricted", "GET", "/auth/me", 200, {}),
    Case("POST /auth/session", "admin-exchange", "admin", "POST", "/auth/session", 200, {}),
    # the seeded admin has no local password (SSO-style account), so the only refusals reachable without changing state are these
    Case("POST /auth/change-password", "no-local-password", "admin", "POST", "/auth/change-password", 403,
         {"json": {"current_password": "x", "new_password": "Another-password-123"}}),
    Case("POST /auth/change-password", "invalid-json", "admin", "POST", "/auth/change-password", 400,
         {"content": "not json", "headers": {"content-type": "application/json"}}),
    Case("POST /auth/logout", "public", None, "POST", "/auth/logout", 200, {}),
    Case("POST /auth/accept-invite", "invalid-token", None, "POST", "/auth/accept-invite", 400,
         {"json": {"token": "not-a-token", "password": "Another-password-123"}}),
    Case("POST /auth/reset-password", "invalid-token", None, "POST", "/auth/reset-password", 400,
         {"json": {"token": "not-a-token", "password": "Another-password-123"}}),
    Case("POST /auth/forgot-password", "mail-not-configured", None, "POST", "/auth/forgot-password", 503,
         {"json": {"email": "nobody@example.test"}}),
    # --- dashboard reads. Known failure 3, fixed in step 17: the overview system tiles are narrowed by system_type
    # (see use_case.py lines 95-96); step 17 changes the overview goldens on purpose.
    Case("GET /dashboard/filters", "admin", "admin", "GET", "/dashboard/filters", 200, {}),
    Case("GET /dashboard/filters", "restricted", "restricted", "GET", "/dashboard/filters", 200, {}),
    Case("GET /dashboard/summary", "admin", "admin", "GET", "/dashboard/summary", 200, {}),
    Case("GET /dashboard/summary", "restricted-in-scope", "restricted", "GET", "/dashboard/summary", 200,
         {"params": {"building_id": 2, "system_type": HVAC}}),
    Case("GET /dashboard/summary", "forbidden-scope", "restricted", "GET", "/dashboard/summary", 403, {}),
    Case("GET /dashboard/summary", "validation-bad-time", "admin", "GET", "/dashboard/summary", 400,
         {"params": {"start_time": "garbage"}}),
    Case("GET /dashboard/overview", "admin", "admin", "GET", "/dashboard/overview", 200, {}),
    Case("GET /dashboard/overview", "restricted-in-scope (step 17: tiles narrowed by system_type, failure 3)",
         "restricted", "GET", "/dashboard/overview", 200, SCOPED),
    Case("GET /dashboard/overview", "forbidden-scope", "restricted", "GET", "/dashboard/overview", 403, {}),
    Case("GET /dashboard/overview", "validation-hours", "admin", "GET", "/dashboard/overview", 422,
         {"params": {"hours": "abc"}}),
    Case("GET /dashboard/trends", "admin", "admin", "GET", "/dashboard/trends", 200, {}),
    Case("GET /dashboard/trends", "restricted-in-scope", "restricted", "GET", "/dashboard/trends", 200, SCOPED),
    Case("GET /dashboard/trends", "forbidden-scope", "restricted", "GET", "/dashboard/trends", 403, {}),
    Case("GET /dashboard/trends", "validation-hours", "admin", "GET", "/dashboard/trends", 422, {"params": {"hours": "abc"}}),
    Case("GET /dashboard/equipment-health", "admin", "admin", "GET", "/dashboard/equipment-health", 200, {}),
    Case("GET /dashboard/equipment-health", "restricted-in-scope", "restricted", "GET", "/dashboard/equipment-health", 200, SCOPED),
    Case("GET /dashboard/equipment-health", "forbidden-scope", "restricted", "GET", "/dashboard/equipment-health", 403, {}),
    Case("GET /dashboard/equipment-health", "validation-hours", "admin", "GET", "/dashboard/equipment-health", 422,
         {"params": {"hours": "abc"}}),
    # --- alerts
    Case("GET /alerts", "admin", "admin", "GET", "/alerts", 200, {"params": {"limit": 5}}),
    Case("GET /alerts", "restricted-in-scope", "restricted", "GET", "/alerts", 200, SCOPED),
    Case("GET /alerts", "forbidden-scope", "restricted", "GET", "/alerts", 403, {}),
    Case("GET /alerts", "validation-limit", "admin", "GET", "/alerts", 422, {"params": {"limit": 0}}),
    Case("GET /alerts/{alert_id}", "admin", "admin", "GET", lambda c: f"/alerts/{c.alert_ok}", 200, {}),
    Case("GET /alerts/{alert_id}", "restricted-in-scope", "restricted", "GET", lambda c: f"/alerts/{c.alert_ok}", 200, {}),
    Case("GET /alerts/{alert_id}", "forbidden-foreign-record-404", "restricted", "GET", lambda c: f"/alerts/{c.alert_foreign}", 404, {}),
    Case("GET /alerts/{alert_id}", "unknown-alert", "admin", "GET", "/alerts/999999", 404, {}),
    Case("POST /alerts/{alert_id}/explain", "admin", "admin", "POST", lambda c: f"/alerts/{c.alert_ok}/explain", 200, {}),
    Case("POST /alerts/{alert_id}/explain", "forbidden-no-permission", "restricted", "POST", lambda c: f"/alerts/{c.alert_ok}/explain", 403, {}),
    Case("POST /alerts/{alert_id}/explain", "unknown-alert", "admin", "POST", "/alerts/999999/explain", 404, {}),
    # --- incidents. M1 (incident isolation) is fixed in step 17; the restricted and foreign goldens record the current behaviour.
    Case("GET /incidents", "admin", "admin", "GET", "/incidents", 200, {}),
    Case("GET /incidents", "restricted-in-scope (step 17: M1 incident isolation)", "restricted", "GET", "/incidents", 200, SCOPED),
    Case("GET /incidents", "forbidden-scope", "restricted", "GET", "/incidents", 403, {}),
    Case("GET /incidents", "validation-unknown-building", "admin", "GET", "/incidents", 400, {"params": {"building": "NOPE"}}),
    Case("GET /incidents/{incident_id}", "admin", "admin", "GET", lambda c: f"/incidents/{c.incident_ok}", 200, {}),
    Case("GET /incidents/{incident_id}", "restricted-in-scope", "restricted", "GET", lambda c: f"/incidents/{c.incident_ok}", 200, {}),
    Case("GET /incidents/{incident_id}", "forbidden-foreign-record-404 (step 17: M1)", "restricted", "GET",
         lambda c: f"/incidents/{c.incident_foreign}", 404, {}),
    Case("GET /incidents/{incident_id}", "unknown-incident", "admin", "GET", "/incidents/999999", 404, {}),
    Case("GET /incidents/{incident_id}/evidence", "admin", "admin", "GET", lambda c: f"/incidents/{c.incident_ok}/evidence", 200, {}),
    Case("GET /incidents/{incident_id}/evidence", "restricted-in-scope", "restricted", "GET", lambda c: f"/incidents/{c.incident_ok}/evidence", 200, {}),
    Case("GET /incidents/{incident_id}/evidence", "forbidden-foreign-record-404", "restricted", "GET",
         lambda c: f"/incidents/{c.incident_foreign}/evidence", 404, {}),
    Case("GET /incidents/{incident_id}/evidence", "unknown-incident", "admin", "GET", "/incidents/999999/evidence", 404, {}),
    # --- freshness, liveness, gaps, alert stream
    Case("GET /api/v1/freshness", "admin", "admin", "GET", "/api/v1/freshness", 200, {}),
    Case("GET /api/v1/freshness", "restricted-in-scope", "restricted", "GET", "/api/v1/freshness", 200, SCOPED),
    Case("GET /api/v1/freshness", "forbidden-scope", "restricted", "GET", "/api/v1/freshness", 403, {}),
    Case("GET /api/v1/freshness", "validation-bad-limit", "admin", "GET", "/api/v1/freshness", 400, {"params": {"limit": 0}}),
    Case("GET /api/v1/sources/liveness", "admin", "admin", "GET", "/api/v1/sources/liveness", 200, {}),
    Case("GET /api/v1/sources/liveness", "forbidden-scope", "restricted", "GET", "/api/v1/sources/liveness", 403, {}),
    Case("GET /api/v1/sources/liveness", "forbidden-system-type-ignored", "restricted", "GET", "/api/v1/sources/liveness", 403, SCOPED),
    Case("GET /api/v1/sources/liveness", "validation-bad-limit", "admin", "GET", "/api/v1/sources/liveness", 400, {"params": {"limit": 0}}),
    Case("GET /api/v1/data-gaps", "admin", "admin", "GET", "/api/v1/data-gaps", 200, {}),
    Case("GET /api/v1/data-gaps", "restricted-in-scope", "restricted", "GET", "/api/v1/data-gaps", 200, SCOPED),
    Case("GET /api/v1/data-gaps", "forbidden-scope", "restricted", "GET", "/api/v1/data-gaps", 403, {}),
    Case("GET /api/v1/data-gaps", "validation-bad-limit", "admin", "GET", "/api/v1/data-gaps", 400, {"params": {"limit": 0}}),
    Case("GET /api/v1/alerts/stream/latest", "admin", "admin", "GET", "/api/v1/alerts/stream/latest", 200, {}),
    Case("GET /api/v1/alerts/stream/latest", "forbidden-scope", "restricted", "GET", "/api/v1/alerts/stream/latest", 403, {}),
    Case("GET /api/v1/alerts/stream", "admin", "admin", "GET", "/api/v1/alerts/stream", 200, {"params": {"limit": 3}}),
    Case("GET /api/v1/alerts/stream", "forbidden-scope", "restricted", "GET", "/api/v1/alerts/stream", 403, {}),
    Case("GET /api/v1/alerts/stream", "validation-after-id", "admin", "GET", "/api/v1/alerts/stream", 422, {"params": {"after_id": -1}}),
    # --- analytics and connector test (the connector success path needs an approved outbound endpoint: not covered)
    Case("POST /api/v1/analytics/execute", "admin", "admin", "POST", "/api/v1/analytics/execute", 200, _analytics()),
    Case("POST /api/v1/analytics/execute", "forbidden-system-scope", "restricted", "POST", "/api/v1/analytics/execute", 403, _analytics()),
    Case("POST /api/v1/analytics/execute", "validation-dates", "admin", "POST", "/api/v1/analytics/execute", 422,
         _analytics(start_date="2025-06-30", end_date="2025-06-01")),
    Case("POST /api/v1/connectors/test-connection", "admin-endpoint-not-approved", "admin", "POST",
         "/api/v1/connectors/test-connection", 422, {"json": CONNECTION}),
    Case("POST /api/v1/connectors/test-connection", "forbidden-no-permission", "restricted", "POST",
         "/api/v1/connectors/test-connection", 403, {"json": CONNECTION}),
    Case("POST /api/v1/connectors/test-connection", "validation-extra-field", "admin", "POST",
         "/api/v1/connectors/test-connection", 422, {"json": {**CONNECTION, "extra": 1}}),
    # guided BMS connections: reads and refusals only (no connection is saved, no connector runtime is called). The restricted
    # user holds sources.view for ONE system only, which these routes refuse. Goldens are recorded on the next characterisation run.
    Case("GET /api/v1/bms-connections", "admin-none", "admin", "GET", CONNS, 200, {}),
    Case("GET /api/v1/bms-connections", "forbidden-system-restricted-scope", "restricted", "GET", CONNS, 403, {}),
    Case("GET /api/v1/bms-connections/profiles", "admin", "admin", "GET", f"{CONNS}/profiles", 200, {}),
    Case("GET /api/v1/bms-connections/profiles", "forbidden-system-restricted-scope", "restricted", "GET", f"{CONNS}/profiles", 403, {}),
    Case("GET /api/v1/bms-connections/{connection_id}", "unknown", "admin", "GET", NO_CONN, 404, {}),
    Case("GET /api/v1/bms-connections/{connection_id}", "forbidden-system-restricted-scope", "restricted", "GET", NO_CONN, 403, {}),
    Case("POST /api/v1/bms-connections", "forbidden-no-permission", "restricted", "POST", CONNS, 403, {"json": {}}),
    Case("POST /api/v1/bms-connections", "validation-empty-body", "admin", "POST", CONNS, 422, {"json": {}}),
    Case("PUT /api/v1/bms-connections/{connection_id}", "forbidden-no-permission", "restricted", "PUT", NO_CONN, 403, {"json": {}}),
    Case("DELETE /api/v1/bms-connections/{connection_id}", "forbidden-no-permission", "restricted", "DELETE", NO_CONN, 403, {}),
    Case("DELETE /api/v1/bms-connections/{connection_id}", "unknown", "admin", "DELETE", NO_CONN, 404, {}),
    Case("POST /api/v1/bms-connections/{connection_id}/test", "forbidden-no-permission", "restricted", "POST", f"{NO_CONN}/test", 403, {}),
    # --- dashboard builder
    Case("GET /api/v1/dashboard/widgets", "admin", "admin", "GET", "/api/v1/dashboard/widgets", 200, {}),
    Case("GET /api/v1/dashboard/widgets", "restricted", "restricted", "GET", "/api/v1/dashboard/widgets", 200, {}),
    Case("GET /api/v1/dashboard/layout/default", "admin", "admin", "GET", "/api/v1/dashboard/layout/default", 200, {}),
    Case("GET /api/v1/dashboard/layout/default", "restricted", "restricted", "GET", "/api/v1/dashboard/layout/default", 200, {}),
    Case("GET /api/v1/dashboard/layout", "admin-role-default", "admin", "GET", "/api/v1/dashboard/layout", 200, {}),
    Case("PUT /api/v1/dashboard/layout", "admin", "admin", "PUT", "/api/v1/dashboard/layout", 200, {"json": LAYOUT}),
    Case("PUT /api/v1/dashboard/layout", "validation-widget", "admin", "PUT", "/api/v1/dashboard/layout", 422,
         {"json": {"widgets": [{"widget_id": "overview", "x": 99, "y": 0, "w": 6, "h": 4}]}}),
    Case("PUT /api/v1/dashboard/layout", "unknown-widget", "admin", "PUT", "/api/v1/dashboard/layout", 422,
         {"json": {"widgets": [{"widget_id": "no-such-widget", "x": 0, "y": 0, "w": 6, "h": 4}]}}),
    Case("POST /api/v1/dashboard/layout/restore-default", "admin", "admin", "POST",
         "/api/v1/dashboard/layout/restore-default", 200, {}),
    Case("POST /api/v1/dashboard/layout/restore-default", "restricted", "restricted", "POST",
         "/api/v1/dashboard/layout/restore-default", 200, {}),
    Case("PUT /api/v1/dashboard/layout/default/{role_id}", "admin", "admin", "PUT",
         lambda c: f"/api/v1/dashboard/layout/default/{c.restricted_role}", 200, {"json": LAYOUT}),
    Case("PUT /api/v1/dashboard/layout/default/{role_id}", "forbidden-no-permission", "restricted", "PUT",
         lambda c: f"/api/v1/dashboard/layout/default/{c.restricted_role}", 403, {"json": LAYOUT}),
    Case("PUT /api/v1/dashboard/layout/default/{role_id}", "unknown-role", "admin", "PUT",
         "/api/v1/dashboard/layout/default/999999", 404, {"json": LAYOUT}),
    # --- multiple dashboards (each caller's own; admin starts with none because restore-default above removed the only one)
    Case("GET /api/v1/dashboard/dashboards", "admin-none", "admin", "GET", DASH, 200, {}),
    Case("POST /api/v1/dashboard/dashboards", "admin-blank", "admin", "POST", DASH, 201,
         {"json": {"name": "Operations", "description": "Shift view"}}),
    Case("POST /api/v1/dashboard/dashboards", "duplicate-name-ignores-case", "admin", "POST", DASH, 409,
         {"json": {"name": "operations"}}),
    Case("POST /api/v1/dashboard/dashboards", "validation-empty-name", "admin", "POST", DASH, 422, {"json": {"name": ""}}),
    Case("POST /api/v1/dashboard/dashboards", "validation-both-sources", "admin", "POST", DASH, 422,
         lambda c: {"json": {"name": "Both", "copy_from": _nth(c, ADMIN_MAIL, 0), "from_role_default": True}}),
    Case("POST /api/v1/dashboard/dashboards", "admin-copy", "admin", "POST", DASH, 201,
         lambda c: {"json": {"name": "Operations copy", "copy_from": _nth(c, ADMIN_MAIL, 0)}}),
    Case("POST /api/v1/dashboard/dashboards", "copy-of-someone-elses-is-404", "restricted", "POST", DASH, 404,
         lambda c: {"json": {"name": "Stolen", "copy_from": _nth(c, ADMIN_MAIL, 0)}}),
    Case("POST /api/v1/dashboard/dashboards", "restricted-first-is-default", "restricted", "POST", DASH, 201,
         {"json": {"name": "My view", "from_role_default": True}}),
    Case("GET /api/v1/dashboard/dashboards", "admin-two", "admin", "GET", DASH, 200, {}),
    Case("GET /api/v1/dashboard/dashboards", "restricted-one", "restricted", "GET", DASH, 200, {}),
    # sharing (dashboard.share). No grant is written. Goldens for these are recorded on the next characterisation run.
    Case("GET /api/v1/dashboard/dashboards/share-targets", "admin", "admin", "GET", f"{DASH}/share-targets", 200, {}),
    Case("GET /api/v1/dashboard/dashboards/share-targets", "forbidden-no-permission", "restricted", "GET", f"{DASH}/share-targets", 403, {}),
    Case("GET /api/v1/dashboard/dashboards/{dashboard_id}/grants", "admin-owner", "admin", "GET",
         lambda c: f"{DASH}/{_nth(c, ADMIN_MAIL, 0)}/grants", 200, {}),
    Case("GET /api/v1/dashboard/dashboards/{dashboard_id}/grants", "unknown", "admin", "GET", f"{DASH}/999999/grants", 404, {}),
    Case("GET /api/v1/dashboard/dashboards/{dashboard_id}/grants", "forbidden-no-permission", "restricted", "GET",
         lambda c: f"{DASH}/{_nth(c, ADMIN_MAIL, 0)}/grants", 403, {}),
    Case("PUT /api/v1/dashboard/dashboards/{dashboard_id}/grants", "forbidden-no-permission", "restricted", "PUT",
         lambda c: f"{DASH}/{_nth(c, ADMIN_MAIL, 0)}/grants", 403, {"json": {"grants": []}}),
    Case("PUT /api/v1/dashboard/dashboards/{dashboard_id}/grants", "unknown", "admin", "PUT", f"{DASH}/999999/grants", 404,
         {"json": {"grants": []}}),
    Case("GET /api/v1/dashboard/dashboards/{dashboard_id}", "admin", "admin", "GET",
         lambda c: f"{DASH}/{_nth(c, ADMIN_MAIL, 0)}", 200, {}),
    Case("GET /api/v1/dashboard/dashboards/{dashboard_id}", "unknown", "admin", "GET", f"{DASH}/999999", 404, {}),
    Case("GET /api/v1/dashboard/dashboards/{dashboard_id}", "someone-elses-is-404", "restricted", "GET",
         lambda c: f"{DASH}/{_nth(c, ADMIN_MAIL, 0)}", 404, {}),
    Case("PATCH /api/v1/dashboard/dashboards/{dashboard_id}", "admin-rename", "admin", "PATCH",
         lambda c: f"{DASH}/{_nth(c, ADMIN_MAIL, 0)}", 200, {"json": {"name": "Operations (night)", "description": None}}),
    Case("PATCH /api/v1/dashboard/dashboards/{dashboard_id}", "rename-conflict", "admin", "PATCH",
         lambda c: f"{DASH}/{_nth(c, ADMIN_MAIL, 0)}", 409, {"json": {"name": "Operations copy"}}),
    Case("PATCH /api/v1/dashboard/dashboards/{dashboard_id}", "validation-nothing-to-change", "admin", "PATCH",
         lambda c: f"{DASH}/{_nth(c, ADMIN_MAIL, 0)}", 422, {"json": {}}),
    Case("PATCH /api/v1/dashboard/dashboards/{dashboard_id}", "someone-elses-is-404", "restricted", "PATCH",
         lambda c: f"{DASH}/{_nth(c, ADMIN_MAIL, 0)}", 404, {"json": {"name": "Hijacked"}}),
    Case("PUT /api/v1/dashboard/dashboards/{dashboard_id}/layout", "admin", "admin", "PUT",
         lambda c: f"{DASH}/{_nth(c, ADMIN_MAIL, 0)}/layout", 200, {"json": LAYOUT}),
    Case("PUT /api/v1/dashboard/dashboards/{dashboard_id}/layout", "validation-widget", "admin", "PUT",
         lambda c: f"{DASH}/{_nth(c, ADMIN_MAIL, 0)}/layout", 422,
         {"json": {"widgets": [{"widget_id": "overview", "x": 99, "y": 0, "w": 6, "h": 4}]}}),
    Case("PUT /api/v1/dashboard/dashboards/{dashboard_id}/layout", "someone-elses-is-404", "restricted", "PUT",
         lambda c: f"{DASH}/{_nth(c, ADMIN_MAIL, 0)}/layout", 404, {"json": LAYOUT}),
    Case("POST /api/v1/dashboard/dashboards/{dashboard_id}/default", "admin", "admin", "POST",
         lambda c: f"{DASH}/{_nth(c, ADMIN_MAIL, 1)}/default", 200, {}),
    Case("POST /api/v1/dashboard/dashboards/{dashboard_id}/default", "someone-elses-is-404", "restricted", "POST",
         lambda c: f"{DASH}/{_nth(c, ADMIN_MAIL, 0)}/default", 404, {}),
    Case("POST /api/v1/dashboard/dashboards/{dashboard_id}/reset", "admin", "admin", "POST",
         lambda c: f"{DASH}/{_nth(c, ADMIN_MAIL, 0)}/reset", 200, {}),
    Case("POST /api/v1/dashboard/dashboards/{dashboard_id}/reset", "someone-elses-is-404", "restricted", "POST",
         lambda c: f"{DASH}/{_nth(c, ADMIN_MAIL, 0)}/reset", 404, {}),
    Case("DELETE /api/v1/dashboard/dashboards/{dashboard_id}", "someone-elses-is-404", "restricted", "DELETE",
         lambda c: f"{DASH}/{_nth(c, ADMIN_MAIL, 0)}", 404, {}),
    Case("DELETE /api/v1/dashboard/dashboards/{dashboard_id}", "admin-default-promotes-the-other", "admin", "DELETE",
         lambda c: f"{DASH}/{_nth(c, ADMIN_MAIL, 1)}", 200, {}),
    Case("DELETE /api/v1/dashboard/dashboards/{dashboard_id}", "unknown", "admin", "DELETE", f"{DASH}/999999", 404, {}),
    # --- admin: reads
    Case("GET /admin/permissions", "admin", "admin", "GET", "/admin/permissions", 200, {}),
    Case("GET /admin/permissions", "forbidden-no-permission", "restricted", "GET", "/admin/permissions", 403, {}),
    Case("GET /admin/roles", "admin", "admin", "GET", "/admin/roles", 200, {}),
    Case("GET /admin/roles", "forbidden-no-permission", "restricted", "GET", "/admin/roles", 403, {}),
    Case("GET /admin/scope-options", "admin", "admin", "GET", "/admin/scope-options", 200, {}),
    Case("GET /admin/scope-options", "forbidden-no-permission", "restricted", "GET", "/admin/scope-options", 403, {}),
    Case("GET /admin/users", "admin", "admin", "GET", "/admin/users", 200, {"params": {"q": "char-"}}),
    Case("GET /admin/users", "forbidden-no-permission", "restricted", "GET", "/admin/users", 403, {}),
    Case("GET /admin/users", "validation-status", "admin", "GET", "/admin/users", 422, {"params": {"status": "bogus"}}),
    Case("GET /admin/users/{user_id}", "admin", "admin", "GET", lambda c: U(c, c.victim_id), 200, {}),
    Case("GET /admin/users/{user_id}", "forbidden-no-permission", "restricted", "GET", lambda c: U(c, c.victim_id), 403, {}),
    Case("GET /admin/users/{user_id}", "unknown-user", "admin", "GET", "/admin/users/999999", 404, {}),
    Case("GET /admin/users/{user_id}/access", "admin", "admin", "GET", lambda c: U(c, c.victim_id) + "/access", 200, {}),
    Case("GET /admin/users/{user_id}/access", "forbidden-no-permission", "restricted", "GET", lambda c: U(c, c.victim_id) + "/access", 403, {}),
    Case("GET /admin/audit", "admin", "admin", "GET", "/admin/audit", 200, {"params": {"action": "no.such.action"}}),
    Case("GET /admin/audit", "forbidden-no-permission", "restricted", "GET", "/admin/audit", 403, {}),
    Case("GET /admin/audit", "validation-range", "admin", "GET", "/admin/audit", 422,
         {"params": {"occurred_after": "2026-02-01T00:00:00Z", "occurred_before": "2026-01-01T00:00:00Z"}}),
    # --- admin: writes (roles, users, invitations)
    Case("POST /admin/roles", "admin", "admin", "POST", "/admin/roles", 200,
         {"json": {"name": "char-new-role", "description": "created by the characterisation test"}}),
    Case("POST /admin/roles", "forbidden-no-permission", "restricted", "POST", "/admin/roles", 403, {"json": {"name": "char-x"}}),
    Case("POST /admin/roles", "validation-empty-name", "admin", "POST", "/admin/roles", 422, {"json": {"name": ""}}),
    Case("PATCH /admin/roles/{role_id}", "admin", "admin", "PATCH", lambda c: f"/admin/roles/{c.edit_role}", 200,
         {"json": {"description": "edited", "permission_codes": ["dashboard.view"],
                   "scopes": [{"building_code": MAIN, "system_type_code": HVAC}]}}),
    Case("PATCH /admin/roles/{role_id}", "forbidden-no-permission", "restricted", "PATCH", lambda c: f"/admin/roles/{c.edit_role}", 403,
         {"json": {"description": "x"}}),
    Case("PATCH /admin/roles/{role_id}", "validation-unknown-permission", "admin", "PATCH", lambda c: f"/admin/roles/{c.edit_role}", 422,
         {"json": {"permission_codes": ["no.such.permission"]}}),
    Case("DELETE /admin/roles/{role_id}", "admin", "admin", "DELETE", lambda c: f"/admin/roles/{c.drop_role}", 200, {}),
    Case("DELETE /admin/roles/{role_id}", "forbidden-no-permission", "restricted", "DELETE", lambda c: f"/admin/roles/{c.drop_role}", 403, {}),
    Case("DELETE /admin/roles/{role_id}", "already-deleted", "admin", "DELETE", lambda c: f"/admin/roles/{c.drop_role}", 404, {}),
    Case("PUT /admin/users/{user_id}/access", "admin", "admin", "PUT", lambda c: U(c, c.victim_id) + "/access", 200, _access),
    Case("PUT /admin/users/{user_id}/access", "forbidden-no-permission", "restricted", "PUT", lambda c: U(c, c.victim_id) + "/access", 403,
         {"json": {"role_ids": [], "personal": {"permission_codes": [], "scopes": []}}}),
    Case("PUT /admin/users/{user_id}/access", "validation-missing-fields", "admin", "PUT", lambda c: U(c, c.victim_id) + "/access", 422, {"json": {}}),
    Case("PATCH /admin/users/{user_id}", "admin", "admin", "PATCH", lambda c: U(c, c.victim_id), 200, {"json": {"display_name": "Char Victim Renamed"}}),
    Case("PATCH /admin/users/{user_id}", "forbidden-no-permission", "restricted", "PATCH", lambda c: U(c, c.victim_id), 403, {"json": {"display_name": "x"}}),
    Case("PATCH /admin/users/{user_id}", "validation-status", "admin", "PATCH", lambda c: U(c, c.victim_id), 422, {"json": {"status": "bogus"}}),
    Case("POST /admin/users/{user_id}/disable", "admin", "admin", "POST", lambda c: U(c, c.victim_id) + "/disable", 200, {}),
    Case("POST /admin/users/{user_id}/disable", "forbidden-no-permission", "restricted", "POST", lambda c: U(c, c.victim_id) + "/disable", 403, {}),
    Case("POST /admin/users/{user_id}/enable", "admin", "admin", "POST", lambda c: U(c, c.victim_id) + "/enable", 200, {}),
    Case("POST /admin/users/{user_id}/enable", "unknown-user", "admin", "POST", "/admin/users/999999/enable", 404, {}),
    Case("POST /admin/users/{user_id}/password-reset", "admin", "admin", "POST", lambda c: U(c, c.login_id) + "/password-reset", 503, {}),
    Case("POST /admin/users/{user_id}/password-reset", "forbidden-no-permission", "restricted", "POST", lambda c: U(c, c.login_id) + "/password-reset", 403, {}),
    Case("POST /admin/users/invitations", "admin", "admin", "POST", "/admin/users/invitations", 503,
         {"json": {"email": "char-invitee@example.test", "display_name": "Char Invitee", "roles": ["Operation"]}}),
    Case("POST /admin/users/invitations", "forbidden-no-permission", "restricted", "POST", "/admin/users/invitations", 403,
         {"json": {"email": "x@example.test", "display_name": "x", "roles": ["Operation"]}}),
    Case("POST /admin/users/invitations", "validation-missing-fields", "admin", "POST", "/admin/users/invitations", 422, {"json": {}}),
    Case("POST /admin/users/{user_id}/invitation/resend", "admin-target-not-invited", "admin", "POST", lambda c: U(c, c.victim_id) + "/invitation/resend", 404, {}),
    Case("POST /admin/users/{user_id}/invitation/resend", "forbidden-no-permission", "restricted", "POST", lambda c: U(c, c.victim_id) + "/invitation/resend", 403, {}),
    Case("DELETE /admin/users/{user_id}/invitation", "admin-no-invitation", "admin", "DELETE", lambda c: U(c, c.victim_id) + "/invitation", 404, {}),
    Case("DELETE /admin/users/{user_id}/invitation", "forbidden-no-permission", "restricted", "DELETE", lambda c: U(c, c.victim_id) + "/invitation", 403, {}),
    Case("GET /admin/audit", "admin-after-writes", "admin", "GET", "/admin/audit", 200, {"params": {"action": "role.created"}}),
    # --- alert, event and incident writes and ingestion (they change what the reads above would show)
    Case("POST /incidents/{incident_id}/status", "restricted-acknowledge", "restricted", "POST", lambda c: f"/incidents/{c.incident_ok}/status", 200, {"json": {"status": "acknowledged"}}),
    Case("POST /incidents/{incident_id}/status", "admin-resolve", "admin", "POST", lambda c: f"/incidents/{c.incident_other}/status", 200, {"json": {"status": "resolved"}}),
    Case("POST /incidents/{incident_id}/status", "conflict-after-resolved", "admin", "POST", lambda c: f"/incidents/{c.incident_other}/status", 409, {"json": {"status": "open"}}),
    Case("POST /incidents/{incident_id}/status", "forbidden-foreign-record-404", "restricted", "POST", lambda c: f"/incidents/{c.incident_foreign}/status", 404, {"json": {"status": "acknowledged"}}),
    Case("POST /incidents/{incident_id}/status", "validation-missing-status", "admin", "POST", lambda c: f"/incidents/{c.incident_ok}/status", 422, {"json": {}}),
    Case("POST /incidents/{incident_id}/status", "unknown-incident", "admin", "POST", "/incidents/999999/status", 404, {"json": {"status": "acknowledged"}}),
    Case("POST /alerts/run", "admin-repeat-run-creates-nothing", "admin", "POST", "/alerts/run", 200, {}),
    Case("POST /alerts/run", "forbidden-scope", "restricted", "POST", "/alerts/run", 403, {}),
    Case("POST /alerts/run", "validation-hours", "admin", "POST", "/alerts/run", 422, {"params": {"hours": 0}}),
    Case("POST /alerts", "admin", "admin", "POST", "/alerts", 201, {"json": ALERT}),
    Case("POST /alerts", "duplicate-409", "admin", "POST", "/alerts", 409, {"json": ALERT}),
    Case("POST /alerts", "forbidden-no-permission", "restricted", "POST", "/alerts", 403, {"json": ALERT}),
    Case("POST /alerts", "validation-unknown-rule", "admin", "POST", "/alerts", 422, {"json": {**ALERT, "rule_id": "NO_SUCH_RULE"}}),
    Case("POST /events", "admin", "admin", "POST", "/events", 201, {"json": EVENT}),
    Case("POST /events", "duplicate-409", "admin", "POST", "/events", 409, {"json": EVENT}),
    Case("POST /events", "forbidden-no-permission", "restricted", "POST", "/events", 403, {"json": EVENT}),
    Case("POST /events", "validation-unknown-type", "admin", "POST", "/events", 422, {"json": {**EVENT, "event_type": "no_such_type"}}),
    Case("POST /api/v1/ingest/batches", "source-key-accepted", "source", "POST", "/api/v1/ingest/batches", 200, lambda c: _batch(c, [_telemetry(c, 12.5)])),
    Case("POST /api/v1/ingest/batches", "replay-same-batch", "source", "POST", "/api/v1/ingest/batches", 200, lambda c: _batch(c, [_telemetry(c, 12.5)])),
    Case("POST /api/v1/ingest/batches", "conflict-same-id-new-content", "source", "POST", "/api/v1/ingest/batches", 409, lambda c: _batch(c, [_telemetry(c, 14.0)])),
    Case("POST /api/v1/ingest/batches", "validation-bad-body", "source", "POST", "/api/v1/ingest/batches", 422, {"json": {"batch_id": "x"}}),
    Case("POST /api/v1/ingest/batches", "user-token-is-not-a-source-key", "admin", "POST", "/api/v1/ingest/batches", 401, lambda c: _batch(c, [_telemetry(c, 12.5)])),
    # inventory snapshots (T2): the seeded source key has no ingest:inventory scope, so both routes answer 403 SCOPE_DENIED;
    # a user token is not a source key. (Goldens for these four are recorded on the next characterisation run.)
    Case("POST /api/v1/ingest/inventory-snapshots", "source-key-without-inventory-scope", "source", "POST", "/api/v1/ingest/inventory-snapshots", 403, {"json": {}}),
    Case("POST /api/v1/ingest/inventory-snapshots", "user-token-is-not-a-source-key", "admin", "POST", "/api/v1/ingest/inventory-snapshots", 401, {"json": {}}),
    Case("GET /api/v1/ingest/inventory-snapshots/state", "source-key-without-inventory-scope", "source", "GET", "/api/v1/ingest/inventory-snapshots/state", 403, {}),
    Case("GET /api/v1/ingest/inventory-snapshots/state", "user-token-is-not-a-source-key", "admin", "GET", "/api/v1/ingest/inventory-snapshots/state", 401, {}),
    # connector manifests + read-only status / mapping review (G2). The seeded source key has no ingest:manifest scope (403); the
    # restricted user holds sources.view for ONE system only, which is refused (a source feeds several systems). Goldens for the
    # cases below are recorded inside the isolated runner (see the work-order report), never by hand.
    Case("POST /api/v1/ingest/manifests", "source-key-without-manifest-scope", "source", "POST", "/api/v1/ingest/manifests", 403, {"json": {}}),
    Case("POST /api/v1/ingest/manifests", "user-token-is-not-a-source-key", "admin", "POST", "/api/v1/ingest/manifests", 401, {"json": {}}),
    Case("GET /api/v1/connectors", "admin", "admin", "GET", "/api/v1/connectors", 200, {}),
    Case("GET /api/v1/connectors", "forbidden-system-restricted-scope", "restricted", "GET", "/api/v1/connectors", 403, {}),
    Case("GET /api/v1/connectors/manifests", "admin-empty-table", "admin", "GET", "/api/v1/connectors/manifests", 200, {}),
    Case("GET /api/v1/connectors/manifests", "forbidden-system-restricted-scope", "restricted", "GET", "/api/v1/connectors/manifests", 403, {}),
    Case("GET /api/v1/connectors/{source}/status", "admin", "admin", "GET", lambda c: f"/api/v1/connectors/{c.source_code}/status", 200, {}),
    Case("GET /api/v1/connectors/{source}/status", "unknown-source-404", "admin", "GET", "/api/v1/connectors/NO-SUCH-SOURCE/status", 404, {}),
    Case("GET /api/v1/connectors/{source}/status", "forbidden-system-restricted-scope", "restricted", "GET", lambda c: f"/api/v1/connectors/{c.source_code}/status", 403, {}),
    Case("GET /api/v1/connectors/{source}/mapping-review", "admin-no-snapshot", "admin", "GET", lambda c: f"/api/v1/connectors/{c.source_code}/mapping-review", 200, {}),
    Case("GET /api/v1/connectors/{source}/mapping-review", "validation-bad-status", "admin", "GET", lambda c: f"/api/v1/connectors/{c.source_code}/mapping-review", 422, {"params": {"status": "zzz"}}),
    Case("GET /api/v1/connectors/{source}/mapping-review", "forbidden-system-restricted-scope", "restricted", "GET", lambda c: f"/api/v1/connectors/{c.source_code}/mapping-review", 403, {}),
    # Discovery routes (slice 4). The admin cases need the rbac policy rows (Identity owner) and a source with a run; goldens for these are
    # recorded inside the isolated runner, never by hand.
    Case("GET /api/v1/discovery/{source}/tree", "forbidden-system-restricted-scope", "restricted", "GET", lambda c: f"/api/v1/discovery/{c.source_code}/tree", 403, {}),
    Case("GET /api/v1/discovery/{source}/gaps", "forbidden-system-restricted-scope", "restricted", "GET", lambda c: f"/api/v1/discovery/{c.source_code}/gaps", 403, {}),
    Case("POST /api/v1/discovery/{source}/discover-now", "forbidden-no-permission", "restricted", "POST", lambda c: f"/api/v1/discovery/{c.source_code}/discover-now", 403, {}),
    # Estate routes (step 4.10, dashboard.view). Same rule: the admin cases need a source with a run, so only the refusals are listed; goldens
    # are recorded inside the isolated runner, never by hand.
    Case("GET /api/v1/estate", "forbidden-system-restricted-scope", "restricted", "GET", "/api/v1/estate", 403, {}),
    Case("GET /api/v1/estate/{source}/nodes", "forbidden-system-restricted-scope", "restricted", "GET", lambda c: f"/api/v1/estate/{c.source_code}/nodes", 403, {}),
    # Merged tree and placement routes (step B): refusals only, like the other discovery and estate routes.
    Case("GET /api/v1/estate/tree", "forbidden-system-restricted-scope", "restricted", "GET", "/api/v1/estate/tree?building=x", 403, {}),
    Case("POST /api/v1/discovery/{source}/placements", "forbidden-no-permission", "restricted", "POST", lambda c: f"/api/v1/discovery/{c.source_code}/placements", 403, {"json": {"external_id": "x", "system": "x"}}),
    Case("POST /api/v1/discovery/{source}/safety-confirmations", "forbidden-no-permission", "restricted", "POST", lambda c: f"/api/v1/discovery/{c.source_code}/safety-confirmations", 403, {"json": {"external_id": "x"}}),
    Case("GET /api/v1/ingest/batches/{batch_id}", "source-key", "source", "GET", f"/api/v1/ingest/batches/{BATCH_ID}", 200, {}),
    Case("GET /api/v1/ingest/batches/{batch_id}", "unknown-batch", "source", "GET", "/api/v1/ingest/batches/00000000-0000-4000-8000-000000000000", 404, {}),
    # --- the destructive user routes last
    Case("DELETE /admin/users/{user_id}", "validation-wrong-confirmation", "admin", "DELETE", lambda c: U(c, c.victim_id), 422, {"json": {"confirm_email": "wrong@example.test"}}),
    Case("DELETE /admin/users/{user_id}", "forbidden-no-permission", "restricted", "DELETE", lambda c: U(c, c.victim_id), 403, {"json": {"confirm_email": "char-victim@example.test"}}),
    Case("DELETE /admin/users/{user_id}", "active-user-409", "admin", "DELETE", lambda c: U(c, c.victim_id), 409, {"json": {"confirm_email": "char-victim@example.test"}}),
    Case("POST /admin/users/{user_id}/disable", "admin-before-delete", "admin", "POST", lambda c: U(c, c.victim_id) + "/disable", 200, {}),
    Case("DELETE /admin/users/{user_id}", "admin", "admin", "DELETE", lambda c: U(c, c.victim_id), 200, {"json": {"confirm_email": "char-victim@example.test"}}),
    # --- ticket teams, after the user routes so their role grants change no earlier golden
    Case("GET /teams", "admin-empty", "admin", "GET", "/teams", 200, {}),
    Case("GET /teams", "forbidden-no-permission", "restricted", "GET", "/teams", 403, {}),
    Case("GET /teams/roles", "admin", "admin", "GET", "/teams/roles", 200, {}),
    Case("GET /teams/roles", "forbidden-no-permission", "restricted", "GET", "/teams/roles", 403, {}),
    Case("GET /teams/options", "admin", "admin", "GET", "/teams/options", 200, {}),
    Case("GET /teams/options", "forbidden-no-permission", "restricted", "GET", "/teams/options", 403, {}),
    Case("GET /teams/people", "admin", "admin", "GET", "/teams/people", 200, {"params": {"q": "char-login"}}),
    Case("GET /teams/people", "forbidden-no-permission", "restricted", "GET", "/teams/people", 403, {"params": {"q": "char"}}),
    Case("GET /teams/people", "validation-short-text", "admin", "GET", "/teams/people", 422, {"params": {"q": "a"}}),
    Case("POST /teams", "admin", "admin", "POST", "/teams", 201, _team),
    Case("POST /teams", "forbidden-no-permission", "restricted", "POST", "/teams", 403, _team),
    Case("POST /teams", "validation-missing-fields", "admin", "POST", "/teams", 422, {"json": {}}),
    Case("PATCH /teams/{team_id}", "admin", "admin", "PATCH", _team_url, 200, {"json": {"notes": "night shift"}}),
    Case("PATCH /teams/{team_id}", "forbidden-no-permission", "restricted", "PATCH", _team_url, 403, {"json": {"notes": "x"}}),
    Case("PATCH /teams/{team_id}", "unknown-team", "admin", "PATCH", "/teams/999999", 404, {"json": {"notes": "x"}}),
    Case("DELETE /teams/{team_id}", "forbidden-no-permission", "restricted", "DELETE", _team_url, 403, {}),
    Case("DELETE /teams/{team_id}", "admin-remove-role", "admin", "DELETE", _team_url, 200, {"params": {"remove_role": "true"}}),
    Case("DELETE /teams/{team_id}", "unknown-team", "admin", "DELETE", "/teams/999999", 404, {}),
    # --- tickets, after the team cases (a team with tickets cannot be deleted)
    Case("POST /teams", "admin-for-tickets", "admin", "POST", "/teams", 201, _ticket_team),
    Case("GET /tickets/options", "admin", "admin", "GET", "/tickets/options", 200, {}),
    Case("GET /tickets/options", "forbidden-no-permission", "restricted", "GET", "/tickets/options", 403, {}),
    Case("POST /tickets", "admin", "admin", "POST", "/tickets", 201, _request),
    Case("POST /tickets", "forbidden-no-permission", "restricted", "POST", "/tickets", 403, _request),
    Case("POST /tickets", "validation-missing-fields", "admin", "POST", "/tickets", 422, {"json": {}}),
    Case("GET /tickets", "admin", "admin", "GET", "/tickets", 200, {"params": {"mine": "true"}}),
    Case("GET /tickets", "forbidden-no-permission", "restricted", "GET", "/tickets", 403, {}),
    Case("GET /tickets/{ticket_id}", "admin", "admin", "GET", _ticket_url(), 200, {}),
    Case("GET /tickets/{ticket_id}", "forbidden-no-permission", "restricted", "GET", _ticket_url(), 403, {}),
    Case("GET /tickets/{ticket_id}", "unknown-ticket", "admin", "GET", "/tickets/999999", 404, {}),
    Case("POST /tickets/{ticket_id}/start", "forbidden-no-permission", "restricted", "POST", _ticket_url("/start"), 403, {}),
    Case("POST /tickets/{ticket_id}/start", "admin", "admin", "POST", _ticket_url("/start"), 200, {}),
    Case("POST /tickets/{ticket_id}/start", "wrong-status", "admin", "POST", _ticket_url("/start"), 409, {}),
    Case("POST /tickets/{ticket_id}/assign", "forbidden-no-permission", "restricted", "POST", _ticket_url("/assign"), 403, {"json": {"owner_user_id": 999999}}),
    Case("POST /tickets/{ticket_id}/assign", "not-a-member", "admin", "POST", _ticket_url("/assign"), 422, {"json": {"owner_user_id": 999999}}),
    Case("POST /tickets/{ticket_id}/assign", "admin", "admin", "POST", _ticket_url("/assign"), 200, lambda c: {"json": {"owner_user_id": _admin_id(c)}}),
    Case("POST /tickets/{ticket_id}/messages", "forbidden-no-permission", "restricted", "POST", _ticket_url("/messages"), 403, {"json": {"kind": "question", "text": "which unit?"}}),
    Case("POST /tickets/{ticket_id}/messages", "validation-empty", "admin", "POST", _ticket_url("/messages"), 422, {"json": {"kind": "question", "text": " "}}),
    Case("POST /tickets/{ticket_id}/messages", "admin", "admin", "POST", _ticket_url("/messages"), 200, {"json": {"kind": "question", "text": "which unit?"}}),
    Case("POST /tickets/{ticket_id}/resolve", "forbidden-no-permission", "restricted", "POST", _ticket_url("/resolve"), 403, {"json": {"reason": "replaced the belt"}}),
    Case("POST /tickets/{ticket_id}/resolve", "validation-empty", "admin", "POST", _ticket_url("/resolve"), 422, {"json": {"reason": " "}}),
    Case("POST /tickets/{ticket_id}/resolve", "admin", "admin", "POST", _ticket_url("/resolve"), 200, {"json": {"reason": "replaced the belt"}}),
    Case("POST /tickets/{ticket_id}/solution", "forbidden-no-permission", "restricted", "POST", _ticket_url("/solution"), 403, {"json": {"approved": True, "reason": "replaced the belt"}}),
    Case("POST /tickets/{ticket_id}/solution", "admin", "admin", "POST", _ticket_url("/solution"), 200, {"json": {"approved": True, "reason": "replaced the belt"}}),
    Case("POST /tickets/{ticket_id}/reopen", "forbidden-no-permission", "restricted", "POST", _ticket_url("/reopen"), 403, {"json": {"note": "noise is back"}}),
    Case("POST /tickets/{ticket_id}/reopen", "validation-empty", "admin", "POST", _ticket_url("/reopen"), 422, {"json": {"note": " "}}),
    Case("POST /tickets/{ticket_id}/reopen", "admin", "admin", "POST", _ticket_url("/reopen"), 200, {"json": {"note": "noise is back"}}),
    # --- device problems; goldens are recorded inside the isolated runner, never by hand
    Case("GET /devices/problems", "admin", "admin", "GET", "/devices/problems", 200, {}),
    Case("GET /devices/{asset_id}/history", "unknown-device", "admin", "GET", "/devices/999999/history", 404, {}),
    Case("POST /devices/{asset_id}/review", "unknown-device", "admin", "POST", "/devices/999999/review", 404, {"json": {"action": "solved"}}),
    Case("POST /devices/{asset_id}/ticket", "forbidden-no-permission", "restricted", "POST", "/devices/999999/ticket", 403, {"json": {"title": "x", "team_id": 1, "priority": "normal"}}),
]
