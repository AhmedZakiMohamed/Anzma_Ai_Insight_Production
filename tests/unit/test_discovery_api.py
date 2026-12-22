"""Slice 4: Discovery routes behind the real Identity middleware and the real rbac matcher, over a fake Identity, a fake Ingestion
(source -> building) and a fake Discovery box. No database. The policy rows are the real ones in app/boxes/identity/impl/rbac.py."""
from __future__ import annotations

import sys
import types
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.api import discovery_api  # noqa: E402
from app.api.auth_middleware import create_middleware  # noqa: E402
from app.boxes.discovery.api import (AssetCandidate, ClassificationRun, DiscoveryError, DiscoveryRun, DiscoveryState, DiscoveryTree, Proposal,  # noqa: E402
                                     TreeNode)
from app.boxes.discovery.impl.box import DiscoveryImpl  # noqa: E402
from app.boxes.identity import api as identity_api  # noqa: E402
from app.boxes.identity.impl import rbac  # noqa: E402
from fakes.identity import FakeIdentity  # noqa: E402

T0 = datetime(2026, 12, 21, 9, 0, tzinfo=timezone.utc)
EVIL = "<script>alert(1)</script>"
RUN = DiscoveryRun(7, "SRC-MAIN", T0, True, 2, 0, 0, 1, 1)
NODES = (TreeNode("n1", None, "unclassified", 0.0, "active", (), "building", EVIL, "/Secret/Vendor/Path", 0),
         TreeNode("n2", "n1", "unclassified", 0.0, "active", ("no_data",), "equipment", "AHU 1", "/Secret/Vendor/Path/n2", 0))
PROPS = (Proposal(11, "n1", "building", 0.9, "rule", "auto_approved", False, (), (), None, None),
         Proposal(12, "n2", "equipment", 0.7, "rule", "needs_review", False, (AssetCandidate(3, 1.0),), ("power_kw",), None, None))


class Ingest:
    def __init__(self):
        self.buildings = {"SRC-MAIN": 5, "SRC-ANNEX": 6}

    def source_status(self, *, building_ids, source_code=None):
        b = self.buildings.get(source_code)
        return [{"source_code": source_code}] if b is not None and (building_ids is None or b in building_ids) else []


class Box:
    def __init__(self):
        self.calls, self.state, self.fail, self.proposals_ = [], DiscoveryState("ok", 7, T0, T0, None, None, 0), None, PROPS
        self.run, self.classified, self.health_ok, self.cls_run, self.multi = RUN, True, True, 7, False

    def _go(self, *call):
        self.calls.append(call)
        if self.fail:
            raise self.fail

    def discovery_state(self, source):
        return self.state

    def latest_tree(self, source, view="physical"):
        self._go("latest_tree", source, view)
        if self.run is None:
            raise DiscoveryError(404, "NO_DISCOVERY_RUN", "none")
        return DiscoveryTree(self.run, NODES, view)

    def latest_classification(self, source):
        self._go("latest_classification", source)
        if not self.classified:
            raise DiscoveryError(404, "NO_CLASSIFICATION", "none")
        return ClassificationRun(3, self.cls_run, source, T0, 5, self.multi, 2, 1, 1)

    def single_building_run(self, source):
        self._go("single_building_run", source)
        ok = self.run is not None and self.classified and self.cls_run == self.run.run_id and not self.multi
        return self.run.run_id if ok else None

    def proposals(self, source, state=None):
        self._go("proposals", source, state)
        if not self.classified:
            raise DiscoveryError(404, "NO_CLASSIFICATION", "none")
        return [p for p in self.proposals_ if state in (None, p.state)]

    def decide(self, proposal_id, approve, decided_by):
        self._go("decide", proposal_id, approve, decided_by)
        return Proposal(proposal_id, "n2", "equipment", 0.7, "rule", "approved" if approve else "rejected", False, (), (), decided_by, T0)

    def discover_now(self, source):
        self._go("discover_now", source)
        return RUN

    def health(self):
        return {"checks": [{"name": "schema", "ok": True}, {"name": "classification", "ok": self.health_ok}]}

    def source_health(self, source):
        """The real rule (the box's source_health) over this fake's reads, not recorded in ``calls``."""
        quiet = types.SimpleNamespace(discovery_state=self.discovery_state, health=self.health,
                                      _latest_run=lambda s: _Silent(self).run,
                                      latest_classification=lambda s: Box.latest_classification(_Silent(self), s))
        return DiscoveryImpl.source_health(quiet, source)


class _Silent:
    """A Box whose reads do not record calls (so a test can count the route's own reads)."""
    def __init__(self, box):
        self.run, self.classified, self.proposals_, self.cls_run, self.multi = box.run, box.classified, box.proposals_, box.cls_run, box.multi
        self.fail, self.calls = box.fail, []

    _go = Box._go


def _authz(uid, permissions, scope):
    return rbac.Authorization(uid, f"u{uid}@example.test", frozenset(permissions), (scope,), (), {p: (scope,) for p in permissions})


USERS = {1: _authz(1, {"*"}, rbac.Scope(None, None)),
         2: _authz(2, {"sources.view"}, rbac.Scope(5, None)),                       # view only, building 5
         3: _authz(3, {"sources.view", "sources.manage"}, rbac.Scope(5, None)),     # manager, building 5
         4: _authz(4, {"dashboard.view"}, rbac.Scope(5, None)),                     # wrong role
         5: _authz(5, {"sources.view"}, rbac.Scope(6, None)),                       # building 6 only
         6: _authz(6, {"sources.view"}, rbac.Scope(5, "HVAC"))}                     # one system only


class Identity(FakeIdentity):
    def __init__(self):
        super().__init__(principals={f"t{n}": identity_api.Principal("user", n, f"u{n}@example.test", "U", 5) for n in USERS})

    async def authorize_request(self, principal, *, method, path, query_params, client_ip, read_json):
        a = USERS[principal.user_id]
        denied = rbac.permission_denial(a, method, path)
        if denied is None:
            a = a.for_permissions([rbac.route_permission(method, path)])
        return identity_api.AccessDecision(denied, False, a, None)


@pytest.fixture
def box():
    return Box()


@pytest.fixture
def client(box, monkeypatch):
    app = FastAPI()
    app.middleware("http")(create_middleware(Identity()))
    app.include_router(discovery_api.create_router(Ingest(), box))
    return TestClient(app)


def call(client, method, path, user, **kw):
    return client.request(method, "/api/v1/discovery" + path, headers={"Authorization": f"Bearer t{user}"} if user else {}, **kw)


READS = ["/SRC-MAIN/tree", "/SRC-MAIN/gaps", "/SRC-MAIN/proposals"]
WRITES = ["/SRC-MAIN/proposals/12/decision", "/SRC-MAIN/discover-now"]
BODY = {"json": {"decision": "approve"}}


@pytest.mark.parametrize("path", READS)
def test_reads_need_a_login_and_sources_view(client, path):
    assert call(client, "GET", path, None).status_code == 401
    assert call(client, "GET", path, 4).status_code == 403            # no sources.view
    assert call(client, "GET", path, 6).status_code == 403            # system-restricted: one source feeds several systems


@pytest.mark.parametrize("path", READS)
def test_another_building_looks_like_an_unknown_source(client, path):
    other, unknown = call(client, "GET", path, 5), call(client, "GET", path.replace("SRC-MAIN", "NOPE"), 1)
    assert other.status_code == unknown.status_code == 404 and other.json() == unknown.json()
    assert call(client, "GET", path, 2).status_code == 200


@pytest.mark.parametrize("path", WRITES)
def test_writes_need_the_manage_permission(client, box, path):
    assert call(client, "POST", path, None, **BODY).status_code == 401
    assert call(client, "POST", path, 2, **BODY).status_code == 403   # sources.view is not enough
    assert [c for c in box.calls if c[0] in ("decide", "discover_now")] == []
    assert call(client, "POST", path, 3, **BODY).status_code == 200


def test_tree_returns_nodes_as_data_with_proposal_and_health_and_no_vendor_path(client, box):
    r = call(client, "GET", "/SRC-MAIN/tree?view=logical&limit=1", 2)
    body = r.json()
    assert r.status_code == 200 and body["view"] == "logical" and body["total"] == 2 and len(body["items"]) == 1
    item = body["items"][0]
    assert item["name"] == EVIL and r.headers["content-type"].startswith("application/json")   # untrusted text, only a JSON string
    assert item["proposal"]["state"] == "auto_approved" and "path" not in item and "/Secret" not in r.text
    assert "healthy" not in body["discovery"] and ("latest_tree", "SRC-MAIN", "logical") in box.calls
    assert item["proposal"]["current"] is True and body["classification"] == {"class_run_id": 3, "run_id": 7, "current": True}
    assert call(client, "GET", "/SRC-MAIN/tree?limit=0", 2).status_code == 422
    box.classified = False
    body = call(client, "GET", "/SRC-MAIN/tree", 1).json()
    assert body["items"][0]["proposal"] is None and body["classification"] is None   # no classification yet: no invented kind


def test_tree_marks_proposals_made_from_another_discovery_run(client, box):
    box.cls_run = 6   # the newest classification was made from an older discovery run than the tree
    body = call(client, "GET", "/SRC-MAIN/tree", 1).json()
    assert body["classification"]["current"] is False and body["items"][0]["proposal"]["current"] is False


def test_gaps_read_the_tree_once_so_run_and_items_are_one_run(client, box):
    body = call(client, "GET", "/SRC-MAIN/gaps", 2).json()
    assert [c for c in box.calls if c[0] == "latest_tree"] == [("latest_tree", "SRC-MAIN", "physical")]
    assert body["run"]["run_id"] == 7 and body["counts"]["no_data"] == 1 and [i["external_id"] for i in body["items"]] == ["n2"]


def test_gaps_report_counts_and_state(client, box):
    body = call(client, "GET", "/SRC-MAIN/gaps", 2).json()
    assert body["counts"]["no_data"] == 1 and body["counts"]["needs_review"] == 1 and body["counts"]["missing"] == 1
    assert body["items"] == [{"external_id": "n2", "name": "AHU 1", "reason": "no_data"}] and body["healthy"] is True


@pytest.mark.parametrize("status", ["never_run", "retrying", "failed", "unverified"])
def test_a_discovery_that_is_not_ok_never_looks_healthy(client, box, status):
    box.state = DiscoveryState(status, 7, T0, T0, None, "UNREACHABLE", 2)
    for path in ("/SRC-MAIN/gaps", "/SRC-MAIN/tree"):
        body = call(client, "GET", path, 2).json()
        assert body["discovery"]["status"] == status and body["discovery"]["last_error_code"] == "UNREACHABLE" and "healthy" not in body["discovery"]
    assert call(client, "GET", "/SRC-MAIN/gaps", 2).json()["healthy"] is False


def test_gaps_are_not_healthy_without_a_run_or_with_an_incomplete_run(client, box):
    box.run = None
    body = call(client, "GET", "/SRC-MAIN/gaps", 1).json()
    assert body["healthy"] is False and body["counts"] is None and body["run"] is None and body["classification"] == "not_run"
    box.run = DiscoveryRun(7, "SRC-MAIN", T0, False, 2, 0, 0, 0, 0)
    assert call(client, "GET", "/SRC-MAIN/gaps", 2).json()["healthy"] is False
    box.run, box.health_ok = RUN, False
    body = call(client, "GET", "/SRC-MAIN/gaps", 2).json()
    assert body["classification"] == "degraded" and body["healthy"] is True   # reported, not part of healthy


def test_proposals_list_filters_by_state_and_a_box_error_keeps_its_code(client, box):
    r = call(client, "GET", "/SRC-MAIN/proposals?state=needs_review", 2)
    assert [p["proposal_id"] for p in r.json()["items"]] == [12] and ("proposals", "SRC-MAIN", "needs_review") in box.calls
    box.classified = False
    r = call(client, "GET", "/SRC-MAIN/proposals", 1)
    assert (r.status_code, r.json()["detail"]["code"]) == (404, "NO_CLASSIFICATION")


def test_decide_records_the_caller_user_id(client, box):
    r = call(client, "POST", "/SRC-MAIN/proposals/12/decision", 3, json={"decision": "reject"})
    assert r.status_code == 200 and r.json()["state"] == "rejected" and r.json()["decided_by"] == 3
    assert ("decide", 12, False, 3) in box.calls


def test_decide_refuses_a_proposal_that_is_not_in_the_latest_classification(client, box):
    r = call(client, "POST", "/SRC-MAIN/proposals/99/decision", 3, **BODY)    # stale, unknown or another source's: same answer
    assert (r.status_code, r.json()["detail"]["code"]) == (409, "PROPOSAL_NOT_CURRENT")
    assert not [c for c in box.calls if c[0] == "decide"]


def test_decide_on_a_source_of_another_building_is_not_found_and_changes_nothing(client, box):
    r = call(client, "POST", "/SRC-ANNEX/proposals/12/decision", 3, **BODY)
    assert (r.status_code, r.json()["detail"]["code"]) == (404, "SOURCE_NOT_FOUND") and box.calls == []


def test_decide_validates_the_body(client):
    for body in ({"decision": "maybe"}, {"decision": "approve", "decided_by": 1}, {}):
        assert call(client, "POST", "/SRC-MAIN/proposals/12/decision", 3, json=body).status_code == 422
    assert call(client, "POST", "/SRC-MAIN/proposals/0/decision", 3, **BODY).status_code == 422


def test_decide_box_error_keeps_its_status_and_code(client, box):
    box.fail = None
    box.decide = lambda *a: (_ for _ in ()).throw(DiscoveryError(409, "PROPOSAL_NOT_REVIEWABLE", "m"))
    r = call(client, "POST", "/SRC-MAIN/proposals/11/decision", 3, **BODY)
    assert (r.status_code, r.json()["detail"]["code"]) == (409, "PROPOSAL_NOT_REVIEWABLE")


def test_discover_now_returns_the_state_and_passes_the_failure_reason(client, box):
    r = call(client, "POST", "/SRC-MAIN/discover-now", 3)
    assert r.status_code == 200 and r.json()["run"]["run_id"] == 7 and r.json()["discovery"]["status"] == "ok"
    box.fail = DiscoveryError(502, "DISCOVERY_FAILED", "The connector runtime could not complete discovery.", reason="UNREACHABLE")
    r = call(client, "POST", "/SRC-MAIN/discover-now", 3)
    assert (r.status_code, r.json()["detail"]) == (502, {"code": "DISCOVERY_FAILED", "message": "The connector runtime could not complete discovery.",
                                                         "reason": "UNREACHABLE"})


def test_discover_now_is_paced_like_the_automatic_retry(client, box, monkeypatch):
    now = [datetime(2026, 12, 21, 9, 0, 1, tzinfo=timezone.utc)]   # one second after the last attempt (T0)
    monkeypatch.setattr(discovery_api, "_now", lambda: now[0])
    r = call(client, "POST", "/SRC-MAIN/discover-now", 3)
    assert (r.status_code, r.json()["detail"]["code"], r.headers["Retry-After"]) == (429, "DISCOVERY_TOO_SOON", "300")
    assert not [c for c in box.calls if c[0] == "discover_now"]
    now[0] = datetime(2026, 12, 21, 9, 5, 0, tzinfo=timezone.utc)
    assert call(client, "POST", "/SRC-MAIN/discover-now", 3).status_code == 200
    assert call(client, "POST", "/SRC-MAIN/discover-now", 2).status_code == 403   # sources.manage is still required


def test_discover_now_is_blocked_while_the_credential_was_refused_and_allowed_when_never_run(client, box, monkeypatch):
    monkeypatch.setattr(discovery_api, "_now", lambda: datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc))
    box.state = DiscoveryState("failed", 7, T0, T0, None, "AUTH_FAILED", 1)
    r = call(client, "POST", "/SRC-MAIN/discover-now", 3)
    assert (r.status_code, r.json()["detail"]["code"]) == (409, "DISCOVERY_AUTH_FAILED") and not [c for c in box.calls if c[0] == "discover_now"]
    box.state = DiscoveryState("never_run", None, None, None, None, None, 0)
    assert call(client, "POST", "/SRC-MAIN/discover-now", 3).status_code == 200


def test_without_authentication_reads_work_and_writes_are_refused():
    app = FastAPI()
    app.include_router(discovery_api.create_router(Ingest(), Box()))
    c = TestClient(app)
    assert c.get("/api/v1/discovery/SRC-MAIN/gaps").status_code == 200
    assert c.post("/api/v1/discovery/SRC-MAIN/proposals/12/decision", json={"decision": "approve"}).status_code == 403
    assert c.post("/api/v1/discovery/SRC-MAIN/discover-now").status_code == 403


# ---- a caller of one building sees a source only when its current classification found at most one building
HIDE = {"multi_building": lambda b: setattr(b, "multi", True), "unclassified": lambda b: setattr(b, "classified", False),
        "stale": lambda b: setattr(b, "cls_run", 6)}


@pytest.mark.parametrize("why", HIDE)
@pytest.mark.parametrize("path", READS)
def test_a_source_not_confirmed_single_building_is_not_found_for_one_building_callers(client, box, path, why):
    HIDE[why](box)
    hidden, unknown = call(client, "GET", path, 2), call(client, "GET", path.replace("SRC-MAIN", "NOPE"), 1)
    assert hidden.status_code == 404 and hidden.json() == unknown.json()
    assert [c[0] for c in box.calls] == ["single_building_run"]                       # nothing else was read
    assert call(client, "GET", path, 1).status_code == (404 if why == "unclassified" and "proposals" in path else 200)


@pytest.mark.parametrize("why", HIDE)
def test_a_one_building_manager_cannot_decide_on_a_hidden_source(client, box, why):
    HIDE[why](box)
    r = call(client, "POST", "/SRC-MAIN/proposals/12/decision", 3, **BODY)
    assert (r.status_code, r.json()["detail"]["code"]) == (404, "SOURCE_NOT_FOUND")
    assert not [c for c in box.calls if c[0] in ("decide", "proposals")]
    assert call(client, "POST", "/SRC-MAIN/discover-now", 3).status_code == 200       # the way out of "unclassified" stays open


@pytest.mark.parametrize("path", READS)
def test_a_run_that_lands_during_the_read_hides_the_answer(client, box, path):
    answers = iter([7, None])
    box.single_building_run = lambda source: next(answers)
    assert call(client, "GET", path, 2).status_code == 404
