"""Step 4.10: the estate routes behind the real Identity middleware and the real rbac matcher, over a fake Identity, a fake Ingestion
(source -> building) and the scripted Discovery box of test_discovery_api (its ``source_health`` runs the real rule). The real
DashboardsImpl is used, so the estate view, its scope hand-off and its Discovery-only reads are tested together. No database."""
from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.api import discovery_api, estate_api, route_scope  # noqa: E402
from app.api.auth_middleware import create_middleware  # noqa: E402
from app.boxes.dashboards import api as dashboards_api  # noqa: E402
from app.boxes.dashboards.impl import estate  # noqa: E402
from app.boxes.discovery import api as discovery_box_api  # noqa: E402
from app.boxes.discovery.api import DiscoveryError, DiscoveryRun, DiscoveryState, RawNode, TreeNode  # noqa: E402
from app.boxes.identity import api as identity_api  # noqa: E402
from app.boxes.identity.impl import rbac  # noqa: E402
from fakes.db import FakeDb  # noqa: E402
from fakes.discovery import MemoryStore  # noqa: E402
from fakes.identity import FakeIdentity  # noqa: E402
from test_box_boundaries import ALLOWED, analyze  # noqa: E402
from test_discovery_api import EVIL, RUN, T0, Box, _authz  # noqa: E402

SOURCES = ["/api/v1/estate", "/api/v1/estate/SRC-MAIN/nodes"]
USERS = {1: _authz(1, {"*"}, rbac.Scope(None, None)),
         2: _authz(2, {"dashboard.view", "equipment.view"}, rbac.Scope(5, None)),  # building 5
         3: rbac.Authorization(3, "u3@example.test", frozenset({"dashboard.view", "equipment.view"}),
                               (rbac.Scope(5, None), rbac.Scope(6, None)), (),
                               {p: (rbac.Scope(5, None), rbac.Scope(6, None)) for p in ("dashboard.view", "equipment.view")}),   # buildings 5 and 6
         4: _authz(4, {"sources.view"}, rbac.Scope(5, None)),                      # wrong permission
         5: _authz(5, {"dashboard.view", "equipment.view"}, rbac.Scope(6, None)),  # building 6 only
         6: _authz(6, {"dashboard.view", "equipment.view"}, rbac.Scope(5, "HVAC")),  # one system only
         7: _authz(7, {"dashboard.view"}, rbac.Scope(9, None)),                    # a building with no source
         8: _authz(8, {"dashboard.view"}, rbac.Scope(5, None))}                    # no equipment.view (the seeded Executive role)


class Ingest:
    buildings = {"SRC-MAIN": 5, "SRC-ANNEX": 6}

    def source_status(self, *, building_ids, source_code=None):
        return [{"source_code": s, "building_code": f"B{b}"} for s, b in self.buildings.items()
                if source_code in (None, s) and (building_ids is None or b in building_ids)]


class Identity(FakeIdentity):
    def __init__(self):
        super().__init__(principals={f"t{n}": identity_api.Principal("user", n, f"u{n}@example.test", "U", 5) for n in USERS})

    async def authorize_request(self, principal, *, method, path, query_params, client_ip, read_json):
        a = USERS[principal.user_id]
        denied = rbac.permission_denial(a, method, path)
        if denied is None:
            a = a.for_permissions([rbac.route_permission(method, path)])
        return identity_api.AccessDecision(denied, False, a, None)


def build(box, *, auth=True):
    app = FastAPI()
    if auth:
        app.middleware("http")(create_middleware(Identity()))
    app.include_router(estate_api.create_router(Ingest(), dashboards_api.dashboards_box(None, None, None, box)))
    return TestClient(app)


@pytest.fixture
def box():
    return Box()


@pytest.fixture
def client(box):
    return build(box)


def get(client, path, user):
    return client.get(path, headers={"Authorization": f"Bearer t{user}"} if user else {})


def multi_building(box):
    box.multi = True


# ---- permission and scope
@pytest.mark.parametrize("path", SOURCES)
def test_reads_need_a_login_and_dashboard_view_for_a_whole_building(client, path):
    assert get(client, path, None).status_code == 401
    assert get(client, path, 4).status_code == 403      # sources.view is not dashboard.view
    assert get(client, path, 6).status_code == 403      # system-restricted: one source feeds several systems
    assert get(client, path, 2).status_code == 200


def test_the_summary_lists_only_the_sources_of_the_callers_buildings(client):
    names = lambda user: [s["source"] for s in get(client, "/api/v1/estate", user).json()["sources"]]
    assert names(2) == ["SRC-MAIN"] and names(5) == ["SRC-ANNEX"] and names(3) == ["SRC-ANNEX", "SRC-MAIN"] and names(1) == ["SRC-ANNEX", "SRC-MAIN"]


def test_a_site_with_no_source_is_an_honest_empty_state(client):
    r = get(client, "/api/v1/estate", 7)
    assert r.status_code == 200 and r.json() == {"state": "no_sources", "truncated": False, "sources": []}


def test_another_buildings_source_looks_like_an_unknown_one(client):
    other, unknown = get(client, "/api/v1/estate/SRC-ANNEX/nodes", 2), get(client, "/api/v1/estate/NOPE/nodes", 1)
    assert other.status_code == unknown.status_code == 404 and other.json() == unknown.json()
    assert other.json()["detail"]["code"] == "SOURCE_NOT_FOUND"


def test_with_authentication_off_reads_see_everything(box):
    c = build(box, auth=False)
    assert [s["source"] for s in c.get("/api/v1/estate").json()["sources"]] == ["SRC-ANNEX", "SRC-MAIN"]
    assert c.get("/api/v1/estate/SRC-MAIN/nodes").status_code == 200


def test_a_multi_building_source_is_shown_only_to_callers_of_every_building(client, box):
    multi_building(box)
    assert get(client, "/api/v1/estate", 2).json()["sources"] == [] and get(client, "/api/v1/estate", 2).json()["state"] == "no_sources"
    hidden, unknown = get(client, "/api/v1/estate/SRC-MAIN/nodes", 2), get(client, "/api/v1/estate/NOPE/nodes", 1)
    assert hidden.status_code == 404 and hidden.json() == unknown.json()
    assert len(get(client, "/api/v1/estate", 1).json()["sources"]) == 2
    assert get(client, "/api/v1/estate/SRC-MAIN/nodes", 1).status_code == 200


# ---- the summary
def test_the_summary_counts_are_the_role_labels_and_readings_are_not_linked(client):
    s = get(client, "/api/v1/estate", 2).json()["sources"][0]
    assert s["healthy"] is True and s["building_code"] == "B5" and s["readings"] == "not_linked"
    assert s["run"]["run_id"] == 7 and s["run"]["node_count"] == 2 and s["discovery"]["status"] == "ok"
    assert "classification" not in s and "multi_building" not in s
    assert s["counts"] == {"building": 1, "floor": 0, "room": 0, "device": 1, "other": 0, "lists_no_points": 1,
                           "unmapped_points": 0, "missing": 1}


def test_an_unlabelled_node_is_counted_and_listed_as_other_whatever_its_name_or_type(client, box):
    box.nodes = (TreeNode("x", None, "unclassified", 0.0, "active", (), "building", "Building 1 AHU", None, 0),)
    assert get(client, "/api/v1/estate", 1).json()["sources"][0]["counts"]["other"] == 1
    item = get(client, "/api/v1/estate/SRC-MAIN/nodes?kind=other", 1).json()["items"][0]
    assert (item["kind"], item["safety"], item["safety_confirmed"]) == ("other", None, False)


@pytest.mark.parametrize("status", ["never_run", "retrying", "failed", "unverified"])
def test_a_discovery_that_is_not_ok_is_never_healthy_in_either_route(client, box, status):
    box.state = DiscoveryState(status, 7, T0, T0, None, "UNREACHABLE", 2)
    assert get(client, "/api/v1/estate", 2).json()["sources"][0]["healthy"] is False
    body = get(client, "/api/v1/estate/SRC-MAIN/nodes", 2).json()
    assert body["healthy"] is False and body["discovery"]["last_error_code"] == "UNREACHABLE"


def test_not_healthy_without_a_run_or_with_an_incomplete_run(client, box):
    box.run = None
    s = get(client, "/api/v1/estate",  1).json()["sources"][0]
    assert (s["healthy"], s["run"], s["counts"]) == (False, None, None)
    body = get(client, "/api/v1/estate/SRC-MAIN/nodes", 1)
    assert body.status_code == 200 and body.json()["state"] == "no_discovery" and body.json()["items"] == [] and body.json()["run"] is None
    box.run = DiscoveryRun(7, "SRC-MAIN", T0, False, 2, 0, 0, 0, 0)
    assert get(client, "/api/v1/estate", 2).json()["sources"][0]["healthy"] is False
def test_the_summary_shows_at_most_50_sources_and_says_when_it_cut():
    out = estate.overview(Box(), [(f"S{i:02d}", "B5") for i in range(51)], True)
    assert len(out["sources"]) == 50 and out["truncated"] is True
    assert estate.overview(Box(), [(f"S{i:02d}", "B5") for i in range(50)], True)["truncated"] is False


# ---- the node page
def test_nodes_return_untrusted_text_as_data_and_never_the_vendor_path(client):
    r = get(client, "/api/v1/estate/SRC-MAIN/nodes", 2)
    body = r.json()
    assert r.headers["content-type"].startswith("application/json") and body["state"] == "ok" and body["healthy"] is True
    assert body["total"] == 2 and "classification_current" not in body and body["run"]["run_id"] == 7
    first, second = body["items"]
    assert first["name"] == EVIL and "path" not in first and "/Secret" not in r.text
    assert first == {"external_id": "n1", "parent_external_id": None, "name": EVIL, "vendor_type": "building", "kind": "building",
                     "status": "active", "gaps": [], "lists_no_points": False, "safety": False, "safety_confirmed": False,
                     "readings": "not_linked"}
    assert second["kind"] == "device" and second["gaps"] == ["no_data"] and (second["safety"], second["safety_confirmed"]) == (True, False)
    assert second["lists_no_points"] is True and second["parent_external_id"] == "n1"
    assert "status" not in second["gaps"] and all(i["readings"] == "not_linked" for i in body["items"])   # dashboard words are not used here


def test_nodes_are_paged_and_filtered_by_kind(client):
    page = get(client, "/api/v1/estate/SRC-MAIN/nodes?limit=1&offset=1", 2).json()
    assert page["total"] == 2 and [i["external_id"] for i in page["items"]] == ["n2"] and (page["limit"], page["offset"]) == (1, 1)
    only = get(client, "/api/v1/estate/SRC-MAIN/nodes?kind=building", 2).json()
    assert only["total"] == 1 and only["items"][0]["external_id"] == "n1"
    assert get(client, "/api/v1/estate/SRC-MAIN/nodes?kind=device", 2).json()["items"][0]["external_id"] == "n2"
    assert get(client, "/api/v1/estate/SRC-MAIN/nodes?kind=other", 2).json()["items"] == []
    assert get(client, "/api/v1/estate/SRC-MAIN/nodes?offset=5", 2).json()["items"] == []


@pytest.mark.parametrize("query", ["limit=0", "limit=1001", "offset=-1", "kind=bogus", "kind=folder", "kind=equipment"])
def test_bad_paging_or_kind_is_422(client, query):
    assert get(client, f"/api/v1/estate/SRC-MAIN/nodes?{query}", 2).status_code == 422


def test_the_box_checks_its_own_bounds(box):
    for kind, limit, offset in (("bogus", 10, 0), (None, 0, 0), (None, 1001, 0), (None, 10, -1)):
        with pytest.raises(dashboards_api.DashboardsInvalid):
            estate.nodes(box, "SRC-MAIN", kind, limit, offset, True)


def test_a_stored_confirmation_reaches_the_node_list_from_the_real_box(monkeypatch):
    MemoryStore(sources={"SRC-MAIN": 1}).apply(monkeypatch)
    real = discovery_box_api.discovery_box(FakeDb())
    label = {"system": "Fire alarm", "category": None, "number": None, "vendor": None}
    real.run_discovery_from_nodes("SRC-MAIN", [
        RawNode("b", None, "t", "B", None, 0, True, {**label, "role": "building", "safety": None}),
        RawNode("smoke", "b", "t", "SD-1", None, 1, True, {**label, "role": "device", "safety": True}),       # no floor: needs placing
        RawNode("heat", "b", "t", "HD-1", None, 1, True, {**label, "role": "device", "safety": True})])
    marks = lambda: {i["external_id"]: (i["safety"], i["safety_confirmed"])
                     for i in estate.nodes(real, "SRC-MAIN", "device", 10, 0, True)["items"]}
    assert marks() == {"smoke": (True, False), "heat": (True, False)}
    real.confirm_safety("SRC-MAIN", "smoke", 9)
    assert marks() == {"smoke": (True, True), "heat": (True, False)}


def test_a_discovery_error_keeps_its_code(client, box):
    box.fail = DiscoveryError(503, "SERVICE_UNAVAILABLE", "down")
    r = get(client, "/api/v1/estate/SRC-MAIN/nodes", 2)
    assert (r.status_code, r.json()["detail"]["code"]) == (503, "SERVICE_UNAVAILABLE")


# ---- boundaries
def test_the_box_reads_only_the_discovery_public_api():
    path = Path(estate.__file__)
    mods = {n.module for n in ast.walk(ast.parse(path.read_text(encoding="utf-8"))) if isinstance(n, ast.ImportFrom)}
    assert {m for m in mods if m.startswith("app.")} == {"app.boxes.dashboards.errors", "app.boxes.discovery.api"}


def test_the_matrix_has_one_new_edge_dashboards_to_discovery():
    assert ALLOWED["dashboards"] == {"config", "db", "identity", "analytics", "discovery"}
    box = {"app/boxes/dashboards/api.py": "", "app/boxes/discovery/api.py": "", "app/boxes/chat/api.py": ""}
    ok, _ = analyze({**box, "app/boxes/dashboards/impl/x.py": "from app.boxes.discovery.api import A\n"})
    bad, _ = analyze({**box, "app/boxes/dashboards/impl/x.py": "from app.boxes.chat.api import A\n"})
    impl, _ = analyze({**box, "app/boxes/dashboards/impl/x.py": "from app.boxes.discovery.impl.box import A\n"})
    assert not ok and {v[0] for v in bad} == {"EDGE"} and {v[0] for v in impl} == {"R0-IMPL"}


def test_both_routers_share_one_copy_of_the_scope_rule():
    assert discovery_api._scope is route_scope.scope and discovery_api._in_scope is route_scope.in_scope


# ---- fail closed: a caller of one building sees only sources confirmed single-building
def test_the_node_page_needs_equipment_view_and_the_summary_only_dashboard_view(client):
    assert get(client, "/api/v1/estate", 8).status_code == 200
    assert get(client, "/api/v1/estate/SRC-MAIN/nodes", 8).status_code == 403


@pytest.mark.parametrize("why", ["multi_building", "never_run"])
def test_a_source_not_confirmed_single_building_is_hidden_from_one_building_callers(client, box, why):
    if why == "multi_building":
        box.multi = True
    else:
        box.run = None
    assert get(client, "/api/v1/estate", 2).json() == {"state": "no_sources", "truncated": False, "sources": []}
    hidden, unknown = get(client, "/api/v1/estate/SRC-MAIN/nodes", 2), get(client, "/api/v1/estate/NOPE/nodes", 1)
    assert hidden.status_code == 404 and hidden.json() == unknown.json()
    assert len(get(client, "/api/v1/estate", 1).json()["sources"]) == 2 and get(client, "/api/v1/estate/SRC-MAIN/nodes", 1).status_code == 200


def test_a_hidden_source_costs_one_cheap_read(client, box):
    multi_building(box)
    get(client, "/api/v1/estate", 2), get(client, "/api/v1/estate/SRC-MAIN/nodes", 2)
    assert [c[0] for c in box.calls] == ["single_building_run"] * 2


def test_a_run_that_lands_between_the_check_and_the_tree_read_hides_the_source(client, box):
    box.single_building_run = lambda source: 6          # confirmed for run 6, the tree read returns run 7
    assert get(client, "/api/v1/estate/SRC-MAIN/nodes", 2).status_code == 404
    assert get(client, "/api/v1/estate", 2).json()["sources"] == []


def test_truncated_means_more_visible_sources_and_at_most_50_are_read():
    box = Box()
    confirm = box.single_building_run
    box.single_building_run = lambda s: confirm(s) if s.startswith("S") else None
    shown = [(f"S{i:02d}", "B5") for i in range(50)]
    out = estate.overview(box, shown + [("T-hidden", "B5")], False)
    assert len(out["sources"]) == 50 and out["truncated"] is False
    box.calls.clear()
    out = estate.overview(box, shown + [("S99", "B5")], False)
    assert out["truncated"] is True and sum(c[0] == "latest_tree" for c in box.calls) == 50


def test_one_failing_source_does_not_fail_the_summary(box):
    read = box.source_health

    def health(source):
        if source == "BAD":
            raise DiscoveryError(503, "SERVICE_UNAVAILABLE", "driver text")
        return read(source)
    box.source_health = health
    for all_buildings in (True, False):
        bad, good = estate.overview(box, [("BAD", "B5"), ("SRC-MAIN", "B5")], all_buildings)["sources"]
        assert bad["healthy"] is False and bad["discovery"]["status"] == "unverified" and bad["discovery"]["last_error_code"] == "SERVICE_UNAVAILABLE"
        assert bad["run"] is None and bad["counts"] is None and "driver text" not in str(bad) and good["healthy"] is True
