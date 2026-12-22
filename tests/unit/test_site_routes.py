"""Step B: the merged-tree route and the placement / safety routes behind the real Identity middleware and rbac matcher, over the real
Discovery and Dashboards boxes (in-memory store). No database."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "contract" / "discovery"))
from app.api import discovery_api, estate_api  # noqa: E402
from app.api.auth_middleware import create_middleware  # noqa: E402
from app.boxes.dashboards import api as dashboards_api  # noqa: E402
from app.boxes.discovery import api as discovery_box_api  # noqa: E402
from fakes.db import FakeDb  # noqa: E402
from fakes.discovery_class import ClassStore  # noqa: E402
from test_discovery_site import ACCESS, BMS, node  # noqa: E402
from test_estate_api import Identity  # noqa: E402

TREE = "/api/v1/estate/tree?building=B5"
PLACE, CONFIRM = "/api/v1/discovery/BMS/placements", "/api/v1/discovery/BMS/safety-confirmations"


class Ingest:
    buildings = {"BMS": "B5", "ACC": "B5", "MANY": "B5", "OTHER": "B6"}

    def source_status(self, *, building_ids, source_code=None):
        return [{"source_code": s, "building_code": b} for s, b in self.buildings.items()
                if source_code in (None, s) and (building_ids is None or int(b[1:]) in building_ids)]


@pytest.fixture
def box(monkeypatch):
    ClassStore(sources={"BMS": 1, "ACC": 2, "MANY": 3, "OTHER": 4}).apply(monkeypatch)
    box = discovery_box_api.discovery_box(FakeDb())
    box.run_discovery_from_nodes("BMS", BMS)
    box.run_discovery_from_nodes("ACC", ACCESS)
    box.run_discovery_from_nodes("MANY", [node("x1", "building", number="1"), node("x2", "building", number="2"),
                                          node("xf", "floor", "x1", number="1"), node("secret", "device", "xf", system="Secret system")])
    box.run_discovery_from_nodes("OTHER", [node("of", "floor", number="1")])
    return box


@pytest.fixture
def client(box):
    app = FastAPI()
    app.middleware("http")(create_middleware(Identity()))
    app.include_router(discovery_api.create_router(Ingest(), box))
    app.include_router(estate_api.create_router(Ingest(), dashboards_api.dashboards_box(None, None, None, box)))
    return TestClient(app)


def call(client, method, path, user, **kw):
    return client.request(method, path, headers={"Authorization": f"Bearer t{user}"} if user else {}, **kw)


def test_the_tree_needs_equipment_view_for_a_whole_building(client):
    assert call(client, "GET", TREE, None).status_code == 401
    assert call(client, "GET", TREE, 8).status_code == 403     # dashboard.view only
    assert call(client, "GET", TREE, 6).status_code == 403     # system-restricted
    assert call(client, "GET", "/api/v1/estate/tree", 1).status_code == 422


def test_a_one_building_caller_gets_no_trace_of_a_hidden_source(client):
    r = call(client, "GET", TREE, 2)
    body = r.json()
    assert r.status_code == 200 and body["state"] == "ok" and body["building"] == "B5"
    assert [s["source_code"] for s in body["sources"]] == ["ACC", "BMS"] and "MANY" not in r.text and "Secret system" not in r.text
    everyone = call(client, "GET", TREE, 1).json()
    assert [s["source_code"] for s in everyone["sources"]] == ["ACC", "BMS", "MANY"]
    nothing = call(client, "GET", "/api/v1/estate/tree?building=B6", 2).json()
    assert nothing == {**call(client, "GET", "/api/v1/estate/tree?building=NOPE", 1).json(), "building": "B6"}
    assert nothing["state"] == "no_sources" and nothing["buildings"] == []


@pytest.mark.parametrize("path,body", [(PLACE, {"external_id": "spare", "system": "Fire alarm"}), (CONFIRM, {"external_id": "smoke"})])
def test_writes_need_the_manage_permission(client, path, body):
    assert call(client, "POST", path, None, json=body).status_code == 401
    assert call(client, "POST", path, 2, json=body).status_code == 403     # no sources.manage
    assert call(client, "POST", path, 1, json=body).status_code == 200
    assert call(client, "POST", path, 1, json=body).status_code == 422     # nothing left to change
    assert call(client, "POST", path, 1, json={**body, "extra": 1}).status_code == 422


def test_placing_under_another_sources_room_and_the_codes(client, box):
    ok = call(client, "POST", PLACE, 1, json={"external_id": "spare", "parent_source": "ACC", "parent_external_id": "srv"})
    assert ok.status_code == 200 and call(client, "GET", TREE, 1).json()["needs_placing"] == []
    post = lambda **kw: call(client, "POST", PLACE, 1, json={"external_id": "spare", **kw})
    assert post(parent_source="OTHER", parent_external_id="of").status_code == 409     # another Core building
    assert post(parent_source="NOPE", parent_external_id="of").status_code == 404
    assert call(client, "POST", PLACE, 1, json={"external_id": "nope", "system": "BMS"}).status_code == 404


def test_the_one_building_rule_covers_the_source_and_the_parents_source(client, monkeypatch):
    from app.api import route_scope
    monkeypatch.setattr(discovery_api, "_scope", lambda request, permission, **kw: (frozenset({5}), 7))
    body = {"external_id": "spare", "system": "BMS"}
    hidden = call(client, "POST", "/api/v1/discovery/MANY/placements", 1, json={"external_id": "secret", "system": "BMS"})
    assert hidden.status_code == 404 and hidden.json()["detail"]["code"] == "SOURCE_NOT_FOUND"
    parent = call(client, "POST", PLACE, 1, json={**body, "parent_source": "MANY", "parent_external_id": "xf"})
    assert parent.status_code == 404 and parent.json() == hidden.json()
    assert call(client, "POST", PLACE, 1, json={**body, "system": "Secret system"}).status_code == 422   # a hidden source's system is unknown
    assert route_scope is not None


def test_the_route_hands_the_box_the_runs_it_confirmed(client, box, monkeypatch):
    monkeypatch.setattr(discovery_api, "_scope", lambda request, permission, **kw: (frozenset({5}), 7))
    real = box.single_building_run
    monkeypatch.setattr(box, "single_building_run", lambda source: real(source) and -1)   # the run moved after the check
    for path, body in ((PLACE, {"external_id": "spare", "system": "BMS"}), (CONFIRM, {"external_id": "smoke"})):
        r = call(client, "POST", path, 1, json=body)
        assert r.status_code == 404 and r.json()["detail"]["code"] == "SOURCE_NOT_FOUND"


def test_a_caller_of_every_building_is_not_held_to_a_confirmed_run(client, box):
    assert call(client, "POST", PLACE, 1, json={"external_id": "spare", "system": "Secret system"}).status_code == 200
