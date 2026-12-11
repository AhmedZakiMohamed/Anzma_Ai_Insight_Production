"""Route-list test: every HTTP route of the app has a characterisation case. A new route without a case fails here.

Needs no database. Add a case to route_cases.CASES for a new route (or list it in EXCLUDED with the reason).
"""
import os

from fastapi.routing import APIRoute

from route_cases import CASES, EXCLUDED

# Not APIRoute objects: /openapi.json, /docs, /docs/oauth2-redirect, /redoc (framework) and the /static mount.


def _app_routes():
    os.environ.setdefault("ANZMA_API_TOKEN", "x" * 40)
    import app.main as app_module
    assert not app_module.container.identity.auth_disabled, "route list must be read from the app with auth on"
    return {f"{method} {route.path}" for route in app_module.api.routes if isinstance(route, APIRoute)
            for method in route.methods - {"HEAD", "OPTIONS"}}


def test_every_route_has_a_case():
    routes = _app_routes()
    covered = {case.key for case in CASES}
    missing = sorted(routes - covered - set(EXCLUDED))
    assert not missing, f"routes without a characterisation case (add them to route_cases.CASES): {missing}"


def test_no_case_for_a_removed_route():
    stale = sorted({case.key for case in CASES} - _app_routes())
    assert not stale, f"cases for routes that no longer exist (remove or rename): {stale}"


def test_exclusions_are_only_chat_routes():
    assert all(key.split(" ", 1)[1] in {"/chat", "/chat/questions"} for key in EXCLUDED)
    assert set(EXCLUDED) <= _app_routes()
