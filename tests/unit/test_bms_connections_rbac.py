"""RBAC contract of the Connections feature: backend policy table, seeded roles, and the frontend's nav/route/permission checks must agree.

Root cause of the reported "You do not have access" on /connections: the running API image predated the feature, so its policy table had no
entry for /api/v1/bms-connections and an unmapped route is denied (fail closed). These tests pin that the CURRENT code maps every route and
that no role was widened to make it work. No database, no network.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.boxes.identity.impl import rbac
from tests.unit.test_rbac import ROLE_PERMISSIONS

ROOT = Path(__file__).resolve().parents[2]
CID = "00000000-0000-4000-8000-000000000001"
VIEW = [("GET", "/api/v1/bms-connections"), ("GET", "/api/v1/bms-connections/profiles"), ("GET", f"/api/v1/bms-connections/{CID}")]
MANAGE = [("POST", "/api/v1/bms-connections"), ("PUT", f"/api/v1/bms-connections/{CID}"), ("DELETE", f"/api/v1/bms-connections/{CID}")]
TEST = [("POST", f"/api/v1/bms-connections/{CID}/test")]
ALL_PERMISSIONS = ROLE_PERMISSIONS["Technical"] | {"sources.manage", "users.manage", "roles.manage", "audit.view"}


def allowed(permissions, method, path):
    authz = rbac.Authorization(1, "u@example.test", frozenset(permissions), (rbac.Scope(None, None),))
    return rbac.permission_denial(authz, method, path) is None


def test_every_connections_route_has_a_policy_and_the_documented_permission():
    for method, path in VIEW:
        assert rbac.route_permission(method, path) == "sources.view", (method, path)
    for method, path in MANAGE:
        assert rbac.route_permission(method, path) == "sources.manage", (method, path)
    for method, path in TEST:
        assert rbac.route_permission(method, path) == "connectors.test", (method, path)


def test_every_registered_connections_route_is_mapped():
    from app.main import api
    seen = [(m, r.path) for r in api.routes if getattr(r, "path", "").startswith("/api/v1/bms-connections") for m in r.methods if m not in ("HEAD", "OPTIONS")]
    assert len(seen) >= 7
    for method, path in seen:
        concrete = path.replace("{connection_id}", CID)
        assert rbac.route_permission(method, concrete) is not rbac.UNMAPPED, (method, path)


@pytest.mark.parametrize("role,view,manage,test", [
    ("Administrator", True, True, True), ("Technical", True, False, True), ("Operation", False, False, False), ("Security", False, False, False),
    ("Maintenance", False, False, False), ("Executive", False, False, False)])
def test_seeded_roles_get_exactly_the_documented_access(role, view, manage, test):
    perms = ALL_PERMISSIONS if role == "Administrator" else ROLE_PERMISSIONS[role]
    assert all(allowed(perms, m, p) is view for m, p in VIEW)
    assert all(allowed(perms, m, p) is manage for m, p in MANAGE)
    assert all(allowed(perms, m, p) is test for m, p in TEST)


def test_view_manage_and_test_are_separate_permissions():
    only = lambda code: {code}      # noqa: E731
    assert all(allowed(only("sources.view"), m, p) for m, p in VIEW) and not any(allowed(only("sources.view"), m, p) for m, p in MANAGE + TEST)
    assert all(allowed(only("sources.manage"), m, p) for m, p in MANAGE) and not any(allowed(only("sources.manage"), m, p) for m, p in VIEW + TEST)
    assert all(allowed(only("connectors.test"), m, p) for m, p in TEST) and not any(allowed(only("connectors.test"), m, p) for m, p in VIEW + MANAGE)


def test_the_seeded_role_catalogue_matches_the_test_matrix_and_migration_032_grants_nothing():
    seed = (ROOT / "db/migrations/017_users_roles_rbac.sql").read_text(encoding="utf-8")
    technical = re.search(r"\('Technical'.*?ARRAY\[(.*?)\]::text\[\]", seed, re.S).group(1)
    assert {c for c in re.findall(r"'([a-z_.]+)'", technical)} == ROLE_PERMISSIONS["Technical"]
    assert "sources.manage" not in technical                           # Technical may view and test, never create/edit/delete
    ddl = (ROOT / "db/migrations/032_bms_connections.sql").read_text(encoding="utf-8")
    code = "\n".join(line for line in ddl.splitlines() if not line.lstrip().startswith("--"))
    assert not re.search(r"(INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+(role_permissions|permissions|roles|role_scopes|user_roles)", code, re.I)


def test_frontend_navigation_route_and_actions_use_the_same_permissions_as_the_backend():
    fe = ROOT / "frontend/src"
    nav = (fe / "components/shell/nav.ts").read_text(encoding="utf-8")
    assert re.search(r"to: '/connections',[^}]*requiredPermission: 'sources\.view'", nav)
    router = (fe / "router.tsx").read_text(encoding="utf-8")
    for path in ("connections", "connections/new", "connections/:id", "connections/:id/edit"):
        assert f"path: '{path}'" in router
    assert not re.search(r"path: 'connections[^']*', element: <(?:ModuleGuard|RequirePermission)", router)      # no stricter, hidden guard than the nav item
    pages = {p.name: p.read_text(encoding="utf-8") for p in (fe / "features/connections").glob("*.tsx")}
    assert "can('sources.manage')" in pages["ConnectionsPage.tsx"] and "can('sources.manage')" in pages["ConnectionDetailPage.tsx"]
    assert "can('sources.manage')" in pages["ConnectionWizardPage.tsx"]
    assert "can('connectors.test')" in pages["TestPanel.tsx"]
    # the list page is shown to anyone the API lets in (403 from the server renders the access-denied state): no client-side permission gate on viewing
    assert "can('sources.view')" not in pages["ConnectionsPage.tsx"]
