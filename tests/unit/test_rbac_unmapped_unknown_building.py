"""Middleware contract: unmapped routes and unknown building codes (docs/RBAC_ENFORCEMENT.md)."""
import json
import unittest
from unittest import mock

from fastapi.testclient import TestClient

KNOWN = {"KNOWN": 8, "OWN": 7}  # building codes the fake database knows
BODY = {"analysis": "doors.after_hours", "start_date": "2025-01-01", "end_date": "2025-01-02"}
CHAT = {"message": "doors after hours 2025-01-01 2025-01-02"}


class _Cursor:
    def __init__(self, grants):
        self.grants, self.audit, self.executed, self._one, self._all = grants, [], [], None, []

    def execute(self, query, params=None):
        self.executed.append(" ".join(query.split()))
        self._one, self._all = None, []
        if "SELECT DISTINCT p.permission_code" in query:
            self._all = [{"permission_code": perm, "scope_id": 1, "building_id": building,
                          "system_type_code": system, "email": "u@example.test", "role_name": "R"}
                         for perm, building, system in self.grants]
        elif "INSERT INTO audit_log" in query:
            self.audit.append(params)
        elif "SELECT building_id FROM buildings" in query:
            found = KNOWN.get(params[0])
            self._one = {"building_id": found} if found else None
        elif "SELECT 1 FROM buildings" in query:
            self._one = {"one": 1} if params[0] in KNOWN else None
        elif "max(evaluated_at)" in query:  # freshness handler, reached only when the middleware lets it through
            self._one = {"series_at": None, "source_at": None}
        elif "count(*) AS total" in query:
            self._one = {"total": 0}

    def fetchall(self):
        return self._all

    def fetchone(self):
        return self._one

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


class _Conn:
    def __init__(self, grants):
        self.cur = _Cursor(grants)

    def cursor(self):
        return self.cur

    def commit(self):
        pass

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


def _call(method, url, grants, json_body=None):
    from app import main
    from app.boxes.identity.impl import security
    from app.boxes.identity.impl.auth_service import Principal

    class Auth:
        def resolve(self, _token):
            return Principal("user", 1, "u@example.test", "U", 5)

    conn = _Conn(grants)
    with mock.patch.object(main.container.identity, "auth_disabled", False), \
         mock.patch.object(security, "authenticator", Auth()), \
         mock.patch("app.boxes.db.impl.connection.connect", return_value=conn), \
         mock.patch("app.boxes.analytics.impl.use_case.database_api.get_building_id", return_value=None):
        response = TestClient(main.api, raise_server_exceptions=False).request(
            method, url, headers={"Authorization": "Bearer token"}, json=json_body)
    return response, conn


def _reason(conn):
    return json.loads(conn.cur.audit[0][4])["reason"]


class UnmappedRouteTests(unittest.TestCase):
    def test_unmapped_routes_are_403_and_audited_with_serializable_detail(self):
        for method, url in (("POST", "/api/v1/freshness"), ("GET", "/api/v1/no-such-route")):
            response, conn = _call(method, url, [("sources.view", None, None)])
            self.assertEqual(response.status_code, 403, url)
            self.assertEqual(response.json()["detail"]["code"], "AUTH_FORBIDDEN")
            self.assertEqual(len(conn.cur.audit), 1)
            self.assertEqual(conn.cur.audit[0][2], "api.access_denied")
            self.assertEqual(json.loads(conn.cur.audit[0][4])["permission"], "unmapped")
            self.assertEqual(_reason(conn), "API endpoint has no registered permission policy.")


class UnknownBuildingTests(unittest.TestCase):
    URL = "/api/v1/freshness?building_code=NOPE"
    OWN = [("sources.view", 7, None)]
    ALL = [("sources.view", None, None)]

    def test_restricted_user_unknown_building_is_403_and_audited(self):
        response, conn = _call("GET", self.URL, self.OWN)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(conn.cur.audit[0][2], "api.access_denied")

    def test_restricted_user_cannot_tell_unknown_from_known_not_permitted(self):
        cases = (
            ("GET", "/api/v1/freshness?building_code=%s", None, [("sources.view", 7, None)]),
            ("GET", "/api/v1/freshness?building=%s", None, [("sources.view", 7, None)]),
            ("POST", "/api/v1/analytics/execute", BODY, [("analytics.run", 7, None)]),
            ("POST", "/chat", CHAT, [("chat.use", 7, None)]),
            ("POST", "/api/v1/analytics/execute", {**BODY, "analysis": "devices.offline_frequency"},
             [("analytics.run", 7, None)]),
            ("POST", "/api/v1/analytics/execute", BODY, [("analytics.run", 7, "ACCESS_CONTROL")]),
        )
        for method, url, body, grants in cases:
            seen = []
            for code in ("NOPE", "KNOWN"):
                payload = {**body, "building_code": code} if body else None
                response, conn = _call(method, url % code if "%s" in url else url, grants, payload)
                seen.append((response.status_code, response.json(), conn.cur.audit[0][2], _reason(conn),
                             conn.cur.executed))
            self.assertEqual(seen[0][0], 403, url)
            self.assertEqual(seen[0], seen[1], url)

    def test_all_buildings_user_unknown_building_reaches_the_handler(self):
        response, conn = _call("GET", self.URL, self.ALL)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["total"], 0)
        self.assertEqual(conn.cur.audit[0][2], "api.access_granted")
        response, conn = _call("GET", "/api/v1/freshness?building=NOPE", self.ALL)
        self.assertEqual(response.status_code, 400)
        self.assertIn("Unknown building_code", response.json()["detail"])
        self.assertEqual(conn.cur.audit[0][2], "api.access_granted")  # the handler's 400 is not audited

    def test_all_buildings_limited_systems(self):
        grants = [("sources.view", None, "HVAC")]
        no_system, _ = _call("GET", self.URL, grants)
        other_system, _ = _call("GET", self.URL + "&system_type=CCTV", grants)
        own_system, _ = _call("GET", self.URL + "&system_type=HVAC", grants)
        self.assertEqual((no_system.status_code, other_system.status_code, own_system.status_code), (403, 403, 200))

    def test_all_buildings_from_a_role_without_the_route_permission_does_not_count(self):
        grants = [("alerts.view", None, None), ("sources.view", 7, None)]
        response, _ = _call("GET", self.URL, grants)
        self.assertEqual(response.status_code, 403)


class BodySelectorTests(unittest.TestCase):
    def test_all_buildings_unknown_code_is_rejected_by_the_tool_not_a_wider_query(self):
        response, conn = _call("POST", "/api/v1/analytics/execute",
                               [("analytics.run", None, "ACCESS_CONTROL")], {**BODY, "building_code": "NOPE"})
        self.assertEqual(response.status_code, 422)
        self.assertIn("Unknown building_code", response.json()["detail"])
        self.assertEqual(conn.cur.audit[0][2], "api.access_granted")

    def test_all_buildings_chat_unknown_code_gets_a_cannot_compute_answer(self):
        response, _ = _call("POST", "/chat", [("chat.use", None, "ACCESS_CONTROL"), ("analytics.run", None, "ACCESS_CONTROL")],
                            {**CHAT, "building_code": "NOPE"})
        self.assertEqual(response.status_code, 200)
        self.assertIn("Unknown building_code", response.json()["answer"])


if __name__ == "__main__":
    unittest.main()
