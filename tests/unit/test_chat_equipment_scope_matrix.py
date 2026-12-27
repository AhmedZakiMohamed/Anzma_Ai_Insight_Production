"""Equipment status in chat across accounts, buildings and systems. The real Equipment service and the real page authorization
rules run here; only the SQL read is replaced, by the same building and system filter it applies (db/impl/equipment_health.py)."""
from datetime import datetime, timedelta, timezone

import pytest

from app.boxes.analytics.impl import use_case
from app.boxes.chat import api
from app.boxes.db.api import DbUnavailable, EquipmentHealthData
from app.boxes.identity.impl import rbac
from app.boxes.identity.impl.rbac import Authorization, Scope
from tests.fakes.analytics import FakeAnalytics
from tests.fakes.identity import FakeIdentity
from tests.fakes.scripted_model import ScriptedModel

END = datetime(2026, 11, 16, 21, 45, tzinfo=timezone.utc)
BUILDINGS = {"MAIN": 1, "ANNEX": 2}
SYSTEMS = {"HVAC": " for HVAC", "CCTV": " for CCTV", "ACCESS_CONTROL": " for access control", "NETWORKING": " for the network",
           "FIRE_ALARM": " for the fire alarm"}
# one asset in every building/system pair, each in a different state
STATES = [dict(active_criticals=1), dict(active_warning_alerts=1), dict(reports=False), dict(warnings=2), dict()]
ASSETS = {f"{b} {s} unit": (b, s, STATES[(i + j) % len(STATES)]) for i, b in enumerate(BUILDINGS) for j, s in enumerate(SYSTEMS)}


def row(name, building, system, state):
    base = dict(name=name, system=system, zone=f"{building} zone", building=building, floor="1", active_criticals=0,
                active_warning_alerts=0, reports=True, telemetry=1, heartbeats=0, warnings=0, last_seen=END)
    return {**base, **state}


def read(*, hours, system_codes, building_code, **_):
    rows = [row(n, b, s, st) for n, (b, s, st) in ASSETS.items() if s in system_codes and building_code in (None, b)]
    return EquipmentHealthData(END - timedelta(days=30), END, END - timedelta(hours=hours), END, True, rows)


class Service(FakeAnalytics):
    def __init__(self):
        super().__init__(chat_reads={"data_freshness": {"latest_by_system": {}}, "name_lexicon": list(ASSETS)})
        self.service = use_case.AnalyticsUseCase(None, building_id=BUILDINGS.get)

    def equipment_health(self, hours, **kwargs):
        return self.service.equipment_health(hours, **kwargs)


def account(*roles):
    """roles: (permissions, scopes) pairs, combined as the database combines them."""
    by_permission = {}
    for permissions, scopes in roles:
        for code in permissions:
            by_permission.setdefault(code, set()).update(scopes)
    return Authorization(9, "x@x", frozenset(by_permission), tuple({s for _, scopes in roles for s in scopes}), (),
                         {code: tuple(found) for code, found in by_permission.items()})


VIEW = ("chat.use", "equipment.view")
EVERY = Scope(None, None)
ACCOUNTS = {
    "admin": account((VIEW, [EVERY])),
    "two_systems": account((VIEW, [Scope(None, "ACCESS_CONTROL"), Scope(None, "CCTV")])),
    "one_building_one_system": account((VIEW, [Scope(1, "HVAC")])),
    "one_building": account((VIEW, [Scope(2, None)])),
    "one_system": account((VIEW, [Scope(None, "CCTV")])),
    "crossed_pairs": account((VIEW, [Scope(1, "HVAC"), Scope(2, "CCTV")])),
    "building_plus_system": account((VIEW, [Scope(1, None), Scope(None, "CCTV")])),
    "no_equipment_view": account((("chat.use",), [EVERY])),
    "wide_chat_narrow_equipment": account((("chat.use",), [EVERY]), (("equipment.view",), [Scope(None, "HVAC")])),
    "narrow_chat_wide_equipment": account((("chat.use",), [Scope(1, "HVAC")]), (("equipment.view",), [EVERY])),
    "no_overlap": account((("chat.use",), [Scope(1, None)]), (("equipment.view",), [Scope(2, None)])),
}


def page_shows(authz, building, system) -> bool:
    """The Equipment page's own decision for these filters (route permission, then the gateway's scope checks)."""
    path, params = "/dashboard/equipment-health", {k: v for k, v in (("building", building), ("system_type", system)) if v}
    if rbac.permission_denial(authz, "GET", path):
        return False
    page = authz.for_permissions(["equipment.view"])
    return not rbac.scope_filter_error(page, path, params) and page.allows_scope(BUILDINGS.get(building), system)


def granted(authz, building, system) -> bool:
    """Both permissions chat needs cover this building/system pair."""
    return all(authz.allows(p) and authz.for_permissions([p]).allows_scope(BUILDINGS[building], system) for p in VIEW)


def page_reach(authz) -> set:
    """Every (building, system) the page shows this account under ANY filter choice it accepts, kept to what chat also needs."""
    service, found = use_case.AnalyticsUseCase(None, building_id=BUILDINGS.get), set()
    for building in (None, *BUILDINGS):
        for system in (None, *SYSTEMS):
            if not page_shows(authz, building, system):
                continue
            try:
                items = service.equipment_health(24, system_code=system, building_code=building,
                                                 authorization=authz.for_permissions(["equipment.view"]))["items"]
            except use_case.AnalyticsAuthorizationError:
                continue
            found |= {(r["building"], r["system"]) for r in items if granted(authz, r["building"], r["system"])}
    return found


@pytest.fixture(autouse=True)
def stored(monkeypatch):
    monkeypatch.setattr(use_case.database_api, "get_equipment_health_data", read)


@pytest.mark.parametrize("who", ACCOUNTS)
def test_chat_never_shows_an_asset_outside_the_callers_grant(who):
    authz = ACCOUNTS[who]
    seen = set()
    identity = FakeIdentity()
    identity.building_codes = lambda ids: tuple(code for code, number in BUILDINGS.items() if number in ids)
    box = api.chat_box(ScriptedModel(*["Which one?"] * 9), Service(), identity=identity, use_llm_default=True,
                       db_errors=(DbUnavailable,), mode="conversation")
    for building in (None, *BUILDINGS):
        for system, words in [(None, ""), *SYSTEMS.items()]:
            out = box.answer(api.ChatIn(message="Show me the equipment status" + words, building_code=building),
                             authorization=authz.for_permissions(["chat.use"]))        # as the gateway hands it to chat
            for shown in (out.get("result") or {}).get("rows", []):
                b, s, _ = ASSETS[shown["name"]]
                assert building in (None, b) and system in (None, s), (building, system, shown["name"])
                assert granted(authz, b, s), (who, building, system, shown["name"])
                seen.add((b, s))
            for name, (b, s, _) in ASSETS.items():                                     # nor in the wording or the sources
                if name in out["answer"] or any(name in source["text"] for source in out["sources"]):
                    assert granted(authz, b, s), (who, building, system, name, out["answer"])
    # not vacuous, and exactly the page's reach: chat shows no pair the page withholds, and misses none
    assert seen == page_reach(authz) if authz.allows("chat.use") else not seen
