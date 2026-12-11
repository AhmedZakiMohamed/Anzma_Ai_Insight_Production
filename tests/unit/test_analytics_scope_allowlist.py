"""G-156: the tool_runner allow-list is built from the caller's Identity scope, not from every registered building."""
from datetime import date, time
from unittest import mock

import pytest

from app.boxes.analytics.errors import AnalyticsAuthorizationError
from app.boxes.analytics.impl import use_case
from app.boxes.identity.impl.rbac import Authorization, Scope

BUILDINGS = [{"building_id": 1, "building_code": "A"}, {"building_id": 2, "building_code": "B"}]


class Cur:
    def execute(self, *_a):
        pass

    def fetchall(self):
        return BUILDINGS


def _run(authorization, analysis="doors.after_hours", systems=None):
    seen = []

    def fake_run_tool(name, args, auth_context, registry=None):
        seen.append((args["building"], auth_context))
        return mock.Mock(to_dict=lambda: {})

    with mock.patch.object(use_case, "run_tool", fake_run_tool), \
            mock.patch.object(use_case, "legacy_result_from_envelopes", return_value={}), \
            mock.patch.object(use_case, "ensure_default_tools_registered"):
        use_case.AnalyticsUseCase(None)._execute_with_cursor(
            Cur(), analysis, date(2026, 1, 1), date(2026, 1, 2), None, time(20, 0), systems, authorization)
    return seen


def _authz(*scopes):
    return Authorization(7, "u@example.test", frozenset({"*"}), tuple(scopes))


def test_allow_list_holds_only_the_buildings_the_scope_allows():
    seen = _run(_authz(Scope(1, None)))
    assert [code for code, _ in seen] == ["A"]
    assert seen[0][1].authorized_buildings == frozenset({"A"}) and seen[0][1].subject == "7"


def test_scope_for_another_system_does_not_open_the_analysis():
    seen = _run(_authz(Scope(1, "HVAC"), Scope(2, "ACCESS_CONTROL")))
    assert [code for code, _ in seen] == ["B"]


def test_no_building_in_scope_is_refused_not_run():
    with pytest.raises(AnalyticsAuthorizationError) as exc:
        _run(_authz())
    assert exc.value.code == "ANALYSIS_SCOPE_DENIED"


def test_deployment_token_keeps_every_registered_building():
    seen = _run(None)
    assert [code for code, _ in seen] == ["A", "B"] and seen[0][1].authorized_buildings == frozenset({"A", "B"})
