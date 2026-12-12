"""Characterisation of every non-chat HTTP route: each case is compared with its golden file (status, headers, body).

Cases run in table order against one seeded database (see ../conftest.py). A golden is stored per route key in
golden/<route>.json under the case label. Record on purpose with ANZMA_UPDATE_GOLDEN=1.
"""
import pytest

import char_helpers
from route_cases import CASES, PUBLIC, facts

# Mutating cases (and the ones after them) depend on table order: keep the order, run each case as its own test.


def _resolve(value, c):
    return value(c) if callable(value) else value


@pytest.mark.parametrize("case", CASES, ids=[f"{k.key} [{k.label}]" for k in CASES])
def test_route_behaviour(case, ctx):
    c = facts(ctx)
    response = c.call(case.user, case.method, _resolve(case.url, c), **_resolve(case.kwargs, c))
    assert response.status_code == case.status, f"{case.key} [{case.label}]: {response.status_code} {response.text[:400]}"
    if case.key == "POST /admin/roles" and response.status_code == 200:  # the new role's id is only known now
        c.ids["role"][response.json()["role_id"]] = "<role new>"
    char_helpers.check_golden(case.key, case.label, c.snap(response))


def _first_cases():
    seen = {}
    for case in CASES:
        seen.setdefault(case.key, case)
    return [case for key, case in seen.items() if key not in PUBLIC]


@pytest.mark.parametrize("case", _first_cases(), ids=lambda k: k.key)
def test_no_credentials_is_401(case, ctx):
    """Every protected route answers 401 without credentials (checked before the handler or any scope logic runs)."""
    c = facts(ctx)
    response = c.call(None, case.method, _resolve(case.url, c), **_resolve(case.kwargs, c))
    assert response.status_code == 401, f"{case.key}: {response.status_code} {response.text[:300]}"
    char_helpers.check_golden(case.key, "no-credentials", c.snap(response))
