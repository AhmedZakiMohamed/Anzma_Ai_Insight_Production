"""EBO EWS connector, phase 1. No network, no real data: a fake EwsClient over a synthetic tree (00/Srv/Plant/AHU1 ...)."""
from __future__ import annotations

import base64
import json
import logging
import os
import stat
import subprocess
import sys
import zlib
from pathlib import Path

import pytest

from connectors.ebo_ews import __main__ as cli
from connectors.ebo_ews import discovery as disc
from connectors.ebo_ews.client import (ALLOWED_OPERATIONS, FORBIDDEN_OPERATIONS, AuthenticationFailed, EwsClient,
                                       EwsItem, EwsResult, EwsTimeout, EwsTransportError, HttpStatusError,
                                       IdError, OperationNotAllowed, ZeepEwsClient, flatten_information,
                                       parse_result)
from connectors.ebo_ews.config import ConfigError, EboConfig
from connectors.ebo_ews.connector import EboEwsConnector
from connectors.sdk import AssetDiscoveryConnector, ConnectorLifecycle, load_manifest

REPO = Path(__file__).resolve().parents[2]
PASSWORD = "s3cr3t-PW-xyz"


def cfg(**kw) -> EboConfig:
    base = dict(base_url="https://ebo.example:8443", user="svc", password=PASSWORD, container_batch=5)
    return EboConfig(**{**base, **kw})


def it(i, name=None, typ=None, **kw):
    return EwsItem(i, name or i.split("/")[-1], typ, **kw)


# 00/Srv root (server)
#   Plant (folder, holds Mode)        -> asset
#     AHU1 (device, holds Temp, Fan; also history + alarm children)   -> asset, parent Plant
#     Prog (mentaprogram, holds Counter)                              -> asset kind=program
#     Draw (graphic, holds X)                                         -> never expanded
#     Floor1 "Floor 1" (folder, containers only)                      -> not an asset
#       VAV1 (device, holds Setpoint long, Mode string)               -> asset, parent Plant (skips Floor1)
#   Top (folder, holds Flag)                                          -> asset, parent None
TREE = {
    "00/Srv": [it("00/Srv/Plant", typ="folder"), it("00/Srv/Top", typ="folder")],
    "00/Srv/Plant": [it("11/Srv/Plant/Mode", typ="string"), it("00/Srv/Plant/AHU1", typ="device"),
                     it("00/Srv/Plant/Prog", typ="mentaprogram"), it("00/Srv/Plant/Draw", typ="graphic"),
                     it("00/Srv/Plant/Floor1", "Floor 1", "folder")],
    "00/Srv/Plant/AHU1": [it("11/Srv/Plant/AHU1/Temp", typ="double"), it("01/Srv/Plant/AHU1/Fan", typ="boolean"),
                          it("03/Srv/Plant/AHU1/Temp", typ="trendlog"), it("02/Srv/Plant/AHU1/Alarm", typ="alarm")],
    "00/Srv/Plant/Prog": [it("11/Srv/Plant/Prog/Counter", typ="integer")],
    "00/Srv/Plant/Draw": [it("11/Srv/Plant/Draw/X", typ="double")],
    "00/Srv/Plant/Floor1": [it("00/Srv/Plant/Floor1/VAV1", typ="device")],
    "00/Srv/Plant/Floor1/VAV1": [it("11/Srv/Plant/Floor1/VAV1/Setpoint", typ="long"),
                                 it("11/Srv/Plant/Floor1/VAV1/Mode", typ="string")],
    "00/Srv/Top": [it("11/Srv/Top/Flag", typ="datetime")],
}
DETAILS = {
    "11/Srv/Plant/AHU1/Temp": EwsItem("11/Srv/Plant/AHU1/Temp", "Temp", "double", "Supply air", "degC", "7"),
}
ALL_ASSETS = {"00/Srv/Plant", "00/Srv/Plant/AHU1", "00/Srv/Plant/Prog", "00/Srv/Plant/Floor1/VAV1", "00/Srv/Top"}


class FakeEws:
    def __init__(self, tree=None, *, page_size=None, timeouts=None, invalid=(), whole_timeouts=0, info=None,
                 endless_paging=False, repeat_ref=False):
        self.tree = TREE if tree is None else tree
        self.page_size, self.timeouts, self.invalid = page_size, dict(timeouts or {}), set(invalid)
        self.whole_timeouts, self.endless, self.repeat_ref = whole_timeouts, endless_paging, repeat_ref
        self.info = {"servername": "Srv", "id": "00/Srv"} if info is None else info
        self.calls: list[tuple[str, tuple, str | None]] = []

    def get_web_service_information(self):
        self.calls.append(("GetWebServiceInformation", (), None))
        return self.info

    def get_container_items(self, ids, more_data_ref=None):
        self.calls.append(("GetContainerItems", tuple(ids), more_data_ref))
        if self.whole_timeouts and len(ids) > 1:
            self.whole_timeouts -= 1
            raise EwsTimeout("request timed out")
        errors, items = [], []
        for i in ids:
            if i in self.invalid or i not in self.tree:
                errors.append(IdError(i, "INVALID_ID"))
            elif self.timeouts.get(i, 0) > 0:
                self.timeouts[i] -= 1
                errors.append(IdError(i, "TIMEOUT"))
            else:
                items.extend(self.tree[i])
        if self.endless:
            return EwsResult(tuple(items[:1]), tuple(errors), "same" if self.repeat_ref else f"r{len(self.calls)}")
        if self.page_size:
            start = int(more_data_ref[1:]) if more_data_ref else 0
            more = f"p{start + self.page_size}" if start + self.page_size < len(items) else None
            return EwsResult(tuple(items[start:start + self.page_size]), tuple(errors), more)
        return EwsResult(tuple(items), tuple(errors), None)

    def get_items(self, ids, more_data_ref=None):
        self.calls.append(("GetItems", tuple(ids), more_data_ref))
        return EwsResult(tuple(DETAILS.get(i, EwsItem(i)) for i in ids), (), None)

    def get_enums(self, ids, more_data_ref=None):
        raise AssertionError("not used in phase 1")

    def ops(self, name):
        return [c for c in self.calls if c[0] == name]


def connector(fake=None, **kw):
    fake = fake or FakeEws()
    return EboEwsConnector(cfg(**kw), fake, sleep=lambda s: None), fake


def walk_from(conn, cursor, limit=100):
    pages = []
    while True:
        page = conn.discover_assets(cursor=cursor, limit=limit)
        pages.append(page)
        cursor = page.next_cursor
        if cursor is None:
            return pages


def walk(conn, limit=100):
    return walk_from(conn, None, limit)


def all_assets(pages):
    return [a for p in pages for a in p.items]


def asset_ids(pages):
    return {a.external_id for a in all_assets(pages)}


# ----------------------------------------------------------------------------- SDK compliance, manifest
def test_sdk_protocols_and_manifest():
    conn, fake = connector()
    assert isinstance(conn, ConnectorLifecycle) and isinstance(conn, AssetDiscoveryConnector)
    assert isinstance(fake, EwsClient) and isinstance(ZeepEwsClient(cfg(), invoker=lambda *a: {}), EwsClient)
    path = REPO / "connectors" / "ebo_ews" / "manifest.json"
    manifest = load_manifest(path)
    assert manifest.id == "anzma.ebo-ews" and manifest.authentication_modes == ("digest",)
    assert manifest.capabilities == ("discovery.assets",)
    assert "password" not in path.read_text().lower()
    assert conn.manifest == manifest


def test_import_needs_no_zeep_or_requests_and_makes_no_call():
    code = ("import sys, connectors.ebo_ews.connector, connectors.ebo_ews.__main__; "
            "assert 'zeep' not in sys.modules and 'requests' not in sys.modules")
    subprocess.run([sys.executable, "-c", code], cwd=REPO, check=True)


# ----------------------------------------------------------------------------- allowlist
@pytest.mark.parametrize("op", sorted(FORBIDDEN_OPERATIONS) + ["GetValues", "Nonsense"])
def test_allowlist_refuses_everything_else(op):
    sent = []
    client = ZeepEwsClient(cfg(), invoker=lambda o, p: sent.append(o) or {})
    with pytest.raises(OperationNotAllowed):
        client._send(op, {})
    assert sent == [] and op not in ALLOWED_OPERATIONS


def test_allowlist_passes_exactly_the_four_read_operations():
    sent = []
    client = ZeepEwsClient(cfg(), invoker=lambda o, p: sent.append((o, dict(p))) or {})
    client.get_web_service_information()
    client.get_container_items(["00/Srv"])
    client.get_items(["11/Srv/x"])
    client.get_enums(["1"])
    assert [o for o, _ in sent] == ["GetWebServiceInformation", "GetContainerItems", "GetItems", "GetEnums"]
    assert {o for o, _ in sent} == ALLOWED_OPERATIONS and not (ALLOWED_OPERATIONS & FORBIDDEN_OPERATIONS)
    client.get_container_items(["00/Srv"], "REF")
    assert sent[-1][1] == {"ids": ["00/Srv"], "more_data_ref": "REF"}  # neutral request; the invoker maps it to the WSDL


# ----------------------------------------------------------------------------- auth circuit breaker, secrets
@pytest.mark.parametrize("status", [401, 403])
def test_first_auth_failure_trips_the_client_and_is_never_retried(status):
    calls = []

    def invoker(op, payload):
        calls.append(op)
        raise HttpStatusError(status)

    client = ZeepEwsClient(cfg(), invoker=invoker)
    with pytest.raises(AuthenticationFailed):
        client.get_web_service_information()
    with pytest.raises(AuthenticationFailed):
        client.get_container_items(["00/Srv"])
    assert calls == ["GetWebServiceInformation"] and client.tripped


def test_status_is_read_from_zeep_and_requests_errors():
    from types import SimpleNamespace
    from connectors.ebo_ews.client import _status_of
    assert _status_of(SimpleNamespace(status_code=401)) == 401                         # zeep TransportError
    assert _status_of(SimpleNamespace(response=SimpleNamespace(status_code=403))) == 403  # requests HTTPError (WSDL fetch)
    assert _status_of(SimpleNamespace(response=None)) == 0


def test_other_http_errors_do_not_trip():
    def invoker(op, payload):
        raise HttpStatusError(500)

    client = ZeepEwsClient(cfg(), invoker=invoker)
    with pytest.raises(EwsTransportError):
        client.get_web_service_information()
    assert not client.tripped


def test_connector_breaker_stops_all_calls_until_reconfigured():
    class Rejecting(FakeEws):
        def get_web_service_information(self):
            super().get_web_service_information()
            raise AuthenticationFailed("authentication failed (HTTP 401)")

    fake = Rejecting()
    conn, _ = connector(fake)
    first = conn.test_connection()
    assert not first.ok and first.error_code == "AUTHENTICATION_FAILED" and conn.tripped
    assert not conn.test_connection().ok and conn.health().status == "DISCONNECTED"
    with pytest.raises(AuthenticationFailed):
        conn.discover_assets()
    assert len(fake.calls) == 1  # one SOAP call in total
    fresh, _ = connector()  # reconfiguring = a new connector
    assert fresh.test_connection().ok and not fresh.tripped


def test_discovery_auth_failure_trips_the_connector():
    class Rejecting(FakeEws):
        def get_container_items(self, ids, more_data_ref=None):
            self.calls.append(("GetContainerItems", tuple(ids), None))
            raise AuthenticationFailed("authentication failed (HTTP 403)")

    conn, fake = connector(Rejecting(), root_id="00/Srv")
    with pytest.raises(AuthenticationFailed):
        conn.discover_assets()
    with pytest.raises(AuthenticationFailed):
        conn.discover_points("00/Srv/Plant")
    assert len(fake.calls) == 1 and conn.tripped


def test_password_never_in_repr_or_errors():
    config = cfg()
    conn = EboEwsConnector(config, FakeEws())

    def invoker(op, payload):
        raise RuntimeError(f"boom {PASSWORD}")

    client = ZeepEwsClient(config, invoker=invoker)
    for obj in (config, conn, client):
        assert PASSWORD not in repr(obj) and PASSWORD not in str(obj)
    with pytest.raises(EwsTransportError) as err:
        client.get_web_service_information()
    assert PASSWORD not in str(err.value) and "boom" not in str(err.value)
    for bad in (dict(base_url="ftp://h"), dict(base_url="https://u:" + PASSWORD + "@h"), dict(root_id="11/x")):
        with pytest.raises(ConfigError) as exc:
            cfg(**bad)
        assert PASSWORD not in str(exc.value)
    with pytest.raises(ConfigError) as exc:
        EboConfig.from_env({"EBO_BASE_URL": "https://h", "EBO_USER": "u", "EBO_PASSWORD": PASSWORD, "EBO_MAX_NODES": "x"})
    assert PASSWORD not in str(exc.value)


def test_config_from_env_defaults_and_overrides():
    c = EboConfig.from_env({"EBO_BASE_URL": "https://h:8443/", "EBO_USER": "u", "EBO_PASSWORD": "p"})
    assert (c.verify_tls, c.root_id, c.container_batch, c.request_delay) == (True, None, 5, 0.0)
    assert c.endpoint == "https://h:8443/EcoStruxure/DataExchange" and c.wsdl_url.endswith("?wsdl")
    c = EboConfig.from_env({"EBO_BASE_URL": "https://h", "EBO_USER": "u", "EBO_PASSWORD": "p", "EBO_VERIFY_TLS": "false",
                            "EBO_ROOT_ID": "00/Srv", "EBO_CONTAINER_BATCH": "3", "EBO_MAX_NODES": "10",
                            "EBO_MAX_DEPTH": "2", "EBO_REQUEST_DELAY": "0.5"})
    assert (c.verify_tls, c.root_id, c.container_batch, c.max_nodes, c.max_depth, c.request_delay) == \
        (False, "00/Srv", 3, 10, 2, 0.5)
    with pytest.raises(ConfigError, match="EBO_PASSWORD"):
        EboConfig.from_env({"EBO_BASE_URL": "https://h", "EBO_USER": "u"})


# ----------------------------------------------------------------------------- assets, parents, points
def test_asset_rules_parents_locations_and_graphic_exclusion():
    conn, fake = connector()
    pages = walk(conn)
    assets = {a.external_id: a for a in all_assets(pages)}
    assert set(assets) == ALL_ASSETS and pages[-1].complete and conn.report.complete
    assert "00/Srv/Plant/Floor1" not in assets and "00/Srv" not in assets      # no direct value items
    assert "00/Srv/Plant/Draw" not in assets
    assert all("Draw" not in i for _, ids, _ in fake.ops("GetContainerItems") for i in ids)  # never expanded
    assert assets["00/Srv/Plant"].parent_external_id is None
    assert assets["00/Srv/Plant/AHU1"].parent_external_id == "00/Srv/Plant"
    assert assets["00/Srv/Plant/Floor1/VAV1"].parent_external_id == "00/Srv/Plant"   # skips the non-asset Floor1
    assert assets["00/Srv/Top"].parent_external_id is None
    assert assets["00/Srv/Plant/Floor1/VAV1"].location == "Srv / Plant / Floor 1"
    assert assets["00/Srv/Plant"].location == "Srv" and assets["00/Srv/Plant"].asset_type == "folder"
    assert assets["00/Srv/Plant/AHU1"].asset_type == "device" and assets["00/Srv/Plant/AHU1"].name == "AHU1"
    assert assets["00/Srv/Plant/Prog"].metadata == {"kind": "program"}
    assert assets["00/Srv/Plant/AHU1"].metadata is None
    skipped = conn.report.skipped
    assert skipped["graphic"] == 1 and skipped["alarm"] == 1 and skipped["history"] == 1


def test_points_mapping_units_metadata_and_asset_link():
    conn, _ = connector()
    walk(conn)
    pts = {p.external_id: p for p in conn.discover_points("00/Srv/Plant/AHU1").items}
    assert set(pts) == {"11/Srv/Plant/AHU1/Temp", "01/Srv/Plant/AHU1/Fan"}      # 02 and 03 items are not points
    temp, fan = pts["11/Srv/Plant/AHU1/Temp"], pts["01/Srv/Plant/AHU1/Fan"]
    assert (temp.data_type, temp.unit, temp.name, temp.asset_external_id) == ("float", "degC", "Temp", "00/Srv/Plant/AHU1")
    assert temp.metadata == {"description": "Supply air", "enum_id": "7"}
    assert fan.data_type == "boolean" and fan.metadata is None
    vav = {p.external_id: p for p in conn.discover_points("00/Srv/Plant/Floor1/VAV1").items}
    assert vav["11/Srv/Plant/Floor1/VAV1/Setpoint"].data_type == "integer"          # long -> integer
    assert vav["11/Srv/Plant/Floor1/VAV1/Mode"].data_type == "string"
    assert conn.discover_points("00/Srv/Top").items[0].data_type == "datetime"
    assert conn.discover_points("00/Srv/Plant/Prog").items[0].data_type == "integer"


def test_unit_none_means_unitless_in_the_response_parser():
    result = parse_result({"Items": [{"Id": "11/Srv/a", "Name": "a", "Type": "Double", "Unit": "none", "Value": "1.0"},
                                     {"Id": "11/Srv/b", "Name": "b", "Type": "double", "Unit": "kW"}]})
    assert [i.unit for i in result.items] == [None, "kW"] and result.items[0].type == "double"


# Response shapes copied from the live server's WSDL structure dump (names only, synthetic values).
CONTAINER_RESPONSE = {
    "version": "1.2",
    "GetContainerItemsItems": {"ContainerItem": [
        {"Id": "00/Srv/Plant", "Name": "Plant", "Type": "folder", "Items": {
            "ContainerItems": {"ContainerItem": [{"Id": "00/Srv/Plant/AHU1", "Name": "AHU1", "Type": "device"},
                                                 {"Id": "00/Srv/Plant/Draw", "Name": "Draw", "Type": "graphic"}]},
            "ValueItems": {"ValueItem": [{"Id": "11/Srv/Plant/Mode", "Name": "Mode", "Type": "String", "Unit": "none",
                                          "Writeable": 1, "Forceable": 0, "EnumId": "7"}]},
            "HistoryItems": {"HistoryItem": [{"Id": "03/Srv/Plant/Mode", "Name": "Mode", "Type": "trendlog"}]},
            "AlarmItems": {"AlarmItem": [{"Id": "02/Srv/Plant/Alarm", "Name": "Alarm", "State": 0}]}}},
        {"Id": "00/Srv/Empty", "Name": "Empty", "Type": "folder", "Items": None}]},
    "GetContainerItemsErrorResults": {"ErrorResult": [{"Id": "00/Srv/x", "Message": "TIMEOUT while reading 00/Srv/x"},
                                                      {"Id": "00/Srv/y", "Message": "INVALID_ID"},
                                                      {"Id": "00/Srv/z", "Message": "something else"}]},
    "GetContainerItemsStatus": {"MoreDataAvailable": True, "MoreDataRef": "abc"},
}


def test_parser_reads_the_live_container_response_shape():
    result = parse_result(CONTAINER_RESPONSE)
    assert result.more_data_ref == "abc"
    assert {i.id for i in result.items} == {"00/Srv/Plant/AHU1", "00/Srv/Plant/Draw", "11/Srv/Plant/Mode",
                                            "03/Srv/Plant/Mode", "02/Srv/Plant/Alarm"}
    assert "00/Srv/Plant" not in {i.id for i in result.items}      # the requested container is not its own child
    mode = next(i for i in result.items if i.id == "11/Srv/Plant/Mode")
    assert (mode.type, mode.unit, mode.enum_id) == ("string", None, "7")
    assert [(e.id, e.code) for e in result.errors] == [("00/Srv/x", "TIMEOUT"), ("00/Srv/y", "INVALID_ID"), ("00/Srv/z", "UNKNOWN")]
    assert [e.pattern for e in result.errors][0] == "timeout while reading <x>"   # redacted shape; the raw message is not kept
    assert all("00/Srv" not in e.pattern and "TIMEOUT" not in e.pattern for e in result.errors)


def test_parser_status_without_more_data_and_get_items_shape():
    done = parse_result({"GetContainerItemsItems": {"ContainerItem": []},
                         "GetContainerItemsStatus": {"MoreDataAvailable": False, "MoreDataRef": "stale"}})
    assert done.more_data_ref is None and done.items == ()
    got = parse_result({"GetItemsItems": {"ValueItems": {"ValueItem": [
        {"Id": "11/Srv/a", "Name": "a", "Type": "double", "Description": "d", "Value": "1.5", "Unit": "kW"}]},
        "HistoryItems": None, "AlarmItems": None}, "GetItemsErrorResults": None})
    assert [(i.id, i.unit, i.description) for i in got.items] == [("11/Srv/a", "kW", "d")] and got.errors == ()
    info = flatten_information({"GetWebServiceInformationSystem": {"Version": "6", "Name": "Srv", "Id": "00/Srv"},
                                "GetWebServiceInformationVersion": {"MajorVersion": 1}})
    assert info["name"] == "Srv" and info["id"] == "00/Srv"


def test_batch_size_is_five_by_default_and_configurable():
    conn, fake = connector()
    walk(conn)
    assert max(len(ids) for _, ids, _ in fake.ops("GetContainerItems")) <= 5
    conn2, fake2 = connector(container_batch=2)
    walk(conn2)
    sizes = [len(ids) for _, ids, _ in fake2.ops("GetContainerItems")]
    assert max(sizes) == 2


# ----------------------------------------------------------------------------- root discovery
def test_root_configured_skips_web_service_information():
    conn, fake = connector(root_id="00/Srv")
    walk(conn)
    assert fake.ops("GetWebServiceInformation") == []


def test_root_autodiscovery_tries_candidates_in_order():
    fake = FakeEws(info={"servername": "Wrong", "id": "00/Srv"})
    conn, _ = connector(fake)
    assert asset_ids(walk(conn)) == ALL_ASSETS
    firsts = [ids for op, ids, _ in fake.calls if op == "GetContainerItems"][:2]
    assert firsts == [("00/Wrong",), ("00/Srv",)]


def test_root_autodiscovery_fails_clearly_after_at_most_three_attempts():
    fake = FakeEws(info={"servername": "A", "id": "11/B"})
    conn, _ = connector(fake)
    with pytest.raises(disc.RootDiscoveryFailed, match="EBO_ROOT_ID") as exc:
        conn.discover_assets()
    assert len(fake.ops("GetContainerItems")) <= disc.ROOT_ATTEMPTS
    assert "00/A" not in str(exc.value)  # no ids in the message


# ----------------------------------------------------------------------------- paging, partial failures
def test_moredataref_paging_collects_every_child():
    conn, fake = connector(FakeEws(page_size=1))
    assert asset_ids(walk(conn)) == ALL_ASSETS and conn.report.complete
    assert any(ref for _, _, ref in fake.ops("GetContainerItems"))   # the reference was sent back


@pytest.mark.parametrize("repeat", [False, True])
def test_paging_that_never_ends_is_cut_and_flagged(repeat):
    conn, _ = connector(FakeEws(endless_paging=True, repeat_ref=repeat), root_id="00/Srv")
    page = conn.discover_assets()
    assert not page.complete and conn.report.incomplete_reasons[disc.PAGING_CUT] >= 1


def test_per_id_timeout_is_retried_once_alone_and_can_recover():
    fake = FakeEws(timeouts={"00/Srv/Plant/AHU1": 1})
    conn, _ = connector(fake)
    pages = walk(conn)
    assert pages[-1].complete and "00/Srv/Plant/AHU1" in asset_ids(pages)
    solo = [ids for _, ids, _ in fake.ops("GetContainerItems") if ids == ("00/Srv/Plant/AHU1",)]
    assert len(solo) == 1 and conn.report.retries == 1


def test_persistent_timeout_is_retried_once_then_given_up_and_counted():
    fake = FakeEws(timeouts={"00/Srv/Plant/AHU1": 99})
    conn, _ = connector(fake)
    pages = walk(conn)
    assert not pages[-1].complete and conn.report.incomplete_reasons[disc.CONTAINER_TIMEOUT] == 1
    assert "00/Srv/Plant/AHU1" not in asset_ids(pages)
    assert sum(1 for _, ids, _ in fake.ops("GetContainerItems") if "00/Srv/Plant/AHU1" in ids) == 2  # batch + 1 retry
    assert conn.report.retries == 1


def test_whole_request_timeout_retries_each_id_alone():
    fake = FakeEws(whole_timeouts=1)
    conn, _ = connector(fake)
    pages = walk(conn)
    assert pages[-1].complete and asset_ids(pages) == ALL_ASSETS
    assert conn.report.retries >= 2


def test_invalid_id_is_not_retried_and_makes_the_result_incomplete():
    fake = FakeEws(invalid={"00/Srv/Plant/Floor1"})
    conn, _ = connector(fake)
    pages = walk(conn)
    assert not pages[-1].complete and conn.report.incomplete_reasons[disc.CONTAINER_INVALID] == 1
    assert conn.report.retries == 0 and "00/Srv/Plant/Floor1/VAV1" not in asset_ids(pages)


def test_point_detail_failure_still_emits_the_point_but_flags_it():
    class NoDetail(FakeEws):
        def get_items(self, ids, more_data_ref=None):
            self.calls.append(("GetItems", tuple(ids), None))
            return EwsResult((), tuple(IdError(i, "TIMEOUT") for i in ids), None)

    fake = NoDetail()
    conn, _ = connector(fake)
    walk(conn)
    page = conn.discover_points("00/Srv/Top")
    assert len(page.items) == 1 and page.items[0].data_type == "datetime" and not page.complete
    assert conn.report.incomplete_reasons[disc.POINT_DETAIL_MISSING] == 1
    assert len(fake.ops("GetItems")) == 2  # one try + one retry, then give up


# ----------------------------------------------------------------------------- caps, completeness, cursor
def test_node_cap_marks_incomplete_and_offers_a_resume_cursor():
    conn, fake = connector(max_nodes=3)
    pages = walk(conn)
    assert not pages[-1].complete and pages[-1].next_cursor is None
    assert conn.report.incomplete_reasons[disc.NODE_CAP] == 1 and conn.report.resume_cursor
    first = asset_ids(pages)
    resumed = EboEwsConnector(cfg(max_nodes=1000), fake, sleep=lambda s: None)
    rest = asset_ids(walk_from(resumed, conn.report.resume_cursor))
    assert first | rest == ALL_ASSETS and not (first & rest)


def test_depth_cap_marks_incomplete():
    conn, _ = connector(max_depth=1)
    pages = walk(conn)
    assert not pages[-1].complete and conn.report.incomplete_reasons[disc.DEPTH_CAP] >= 1
    assert "00/Srv/Plant/Floor1/VAV1" not in asset_ids(pages)


def test_limit_pagination_round_trip_returns_every_asset_once():
    conn, _ = connector()
    pages = walk(conn, limit=1)
    ids = [a.external_id for a in all_assets(pages)]
    assert sorted(ids) == sorted(ALL_ASSETS) and len(pages) > 1
    assert all(len(p.items) <= 1 for p in pages) and pages[-1].next_cursor is None and pages[-1].complete
    assert all(p.next_cursor.isascii() and len(p.next_cursor) <= disc.MAX_CURSOR_CHARS for p in pages[:-1])


def test_incomplete_signal_is_cumulative_across_resumed_slices():
    conn, _ = connector(FakeEws(invalid={"00/Srv/Top"}))   # listed early, so later slices must stay incomplete
    pages = walk(conn, limit=1)
    first_bad = next(i for i, p in enumerate(pages) if not p.complete)
    assert all(not p.complete for p in pages[first_bad:]) and len(pages) > first_bad + 1


def test_cursor_encode_decode_round_trip_and_size_bound():
    queue = [disc.Frontier("00/Srv/a", "A", "folder", 2, "00/Srv", "Srv / x"),
             disc.Frontier("00/Srv/b", None, None, 0, None, "")]
    token = disc.encode_cursor(queue, 7, {"depth_cap": 2})
    back, nodes, reasons = disc.decode_cursor(token)
    assert back == queue and nodes == 7 and reasons == {"depth_cap": 2}
    huge = [disc.Frontier(f"00/Srv/{i}-{os.urandom(8).hex()}", "n" * 40, "folder", 1, None, "") for i in range(4000)]
    assert disc.encode_cursor(huge, 0, {}) is None   # too big: never an unbounded string


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode()


def _cur(**over):
    body = {"v": 1, "n": 0, "rc": {}, "q": [["00/x", None, None, 0, None, ""]], **over}
    return _b64(zlib.compress(json.dumps(body).encode()))


@pytest.mark.parametrize("bad", [
    "", "!!!not-base64!!!", _b64(b"junk"), _b64(zlib.compress(b"not json")), _b64(zlib.compress(b"[]")),
    _cur(v=2), _cur(q=[["11/x", None, None, 0, None, ""]]), _cur(q=[["00/x", None, None, -1, None, ""]]),
    _cur(rc={"a": "b"}), _b64(zlib.compress(b"x" * (2 << 20))), "A" * (disc.MAX_CURSOR_CHARS + 1)])
def test_malformed_cursor_raises_a_clear_error(bad):
    conn, fake = connector()
    with pytest.raises(disc.InvalidCursor, match="cursor is malformed"):
        conn.discover_assets(cursor=bad)
    assert fake.calls == []   # rejected before any request


def test_valid_hand_built_cursor_is_accepted():
    conn, _ = connector()
    assert conn.discover_assets(cursor=_cur(q=[["00/Srv/Top", "Top", "folder", 1, None, "Srv"]])).items[0].external_id == "00/Srv/Top"


def test_malformed_points_cursor_and_bad_limits():
    conn, _ = connector(root_id="00/Srv")
    with pytest.raises(disc.InvalidCursor):
        conn.discover_points("00/Srv/Top", cursor="@@@")
    for bad in (0, -1, 1001, True, "5"):
        with pytest.raises(disc.DiscoveryError):
            conn.discover_assets(limit=bad)
    with pytest.raises(disc.DiscoveryError):
        conn.discover_points("11/Srv/Top/Flag")      # not a container id


def test_points_paging_with_cursor():
    conn, _ = connector()
    walk(conn)
    first = conn.discover_points("00/Srv/Plant/AHU1", limit=1)
    assert len(first.items) == 1 and first.next_cursor
    second = conn.discover_points("00/Srv/Plant/AHU1", cursor=first.next_cursor, limit=1)
    assert len(second.items) == 1 and second.next_cursor is None
    assert {first.items[0].external_id, second.items[0].external_id} == {"11/Srv/Plant/AHU1/Temp", "01/Srv/Plant/AHU1/Fan"}


def test_request_delay_is_applied_between_requests():
    sleeps = []
    fake = FakeEws()
    conn = EboEwsConnector(cfg(request_delay=0.25), fake, sleep=sleeps.append)
    walk(conn)
    assert len(sleeps) == len(fake.calls) - 1 and set(sleeps) == {0.25}


# ----------------------------------------------------------------------------- health, logs
def test_health_connected_degraded_and_disconnected():
    conn, _ = connector()
    walk(conn)
    assert conn.health().status == "CONNECTED"
    bad, _ = connector(FakeEws(invalid={"00/Srv/Plant/Floor1"}))
    walk(bad)
    health = bad.health()
    assert health.status == "DEGRADED" and "container_invalid=1" in health.message and "Floor" not in health.message

    class Down(FakeEws):
        def get_web_service_information(self):
            raise EwsTimeout("request timed out")
    down = connector(Down())[0].health()
    assert down.status == "DISCONNECTED" and down.error_code == "TIMEOUT"


def test_logs_and_report_carry_counts_not_names_or_ids(caplog):
    caplog.set_level(logging.DEBUG)
    conn, _ = connector()
    walk(conn)
    conn.discover_points("00/Srv/Plant/AHU1")
    text = " ".join(r.getMessage() for r in caplog.records)
    assert text and not any(s in text for s in ("Srv", "Plant", "AHU1", "Floor", PASSWORD))
    assert not any(s in json.dumps(conn.report.as_dict()) for s in ("Srv", "Plant", "AHU1", "Floor"))


# ----------------------------------------------------------------------------- CLI
def _env(monkeypatch, **extra):
    for k, v in {"EBO_BASE_URL": "https://host.example:8443", "EBO_USER": "svc", "EBO_PASSWORD": PASSWORD, **extra}.items():
        monkeypatch.setenv(k, v)


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes, symlinks or locking (Linux only)")
def test_cli_discover_prints_only_counts_and_writes_a_private_file(monkeypatch, capsys, tmp_path):
    _env(monkeypatch)
    monkeypatch.setattr(cli, "EboEwsConnector", lambda config: EboEwsConnector(config, FakeEws(), sleep=lambda s: None))
    out = tmp_path / "local_out" / "discovery.json"
    assert cli.main(["discover", "--out", str(out)]) == 0
    shown = capsys.readouterr()
    text = shown.out + shown.err
    assert "assets by type" in text and "folder=2" in text and "device=2" in text and "mentaprogram=1" in text
    assert "points by data type" in text and "requests" in text and "incomplete reasons: none" in text
    assert not any(s in text for s in ("Srv", "Plant", "AHU1", "Floor", "host.example", PASSWORD))
    data = json.loads(out.read_text())
    assert len(data["assets"]) == 5 and len(data["points"]) == 7 and data["complete"] is True
    assert stat.S_IMODE(out.stat().st_mode) == 0o600


def test_cli_incomplete_run_exits_3_and_caps_are_overridable(monkeypatch, capsys, tmp_path):
    _env(monkeypatch)
    seen = {}

    def build(config):
        seen["caps"] = (config.max_nodes, config.max_depth)
        return EboEwsConnector(config, FakeEws(), sleep=lambda s: None)
    monkeypatch.setattr(cli, "EboEwsConnector", build)
    assert cli.main(["discover", "--out", str(tmp_path / "o.json"), "--max-nodes", "3", "--max-depth", "4"]) == 3
    assert seen["caps"] == (3, 4) and "node_cap=1" in capsys.readouterr().out


def test_cli_dry_run_sends_nothing_and_shows_no_host_or_secret(monkeypatch, capsys):
    _env(monkeypatch)
    monkeypatch.setattr(cli, "EboEwsConnector", lambda c: pytest.fail("dry run must not build a connector"))
    assert cli.main(["discover", "--dry-run"]) == 0
    text = capsys.readouterr().out
    for op in ("GetWebServiceInformation", "GetContainerItems", "GetItems"):
        assert op in text
    assert "host.example" not in text and PASSWORD not in text


def test_cli_configuration_error_is_clean(monkeypatch, capsys):
    for k in ("EBO_BASE_URL", "EBO_USER", "EBO_PASSWORD"):
        monkeypatch.delenv(k, raising=False)
    assert cli.main(["discover", "--dry-run"]) == 2
    assert "EBO_BASE_URL" in capsys.readouterr().err


def test_cli_counter_keys_from_the_server_are_sanitised():
    assert cli._safe("folder") == "folder" and cli._safe("00/Srv/Plant") == "other" and cli._safe("Has Space") == "other"


# ----------------------------------------------------------------------------- WSDL-driven request building
# Faithful to the signature the live server reported:
#   GetContainerItems(GetContainerItemsIds: ArrayOfIdType, GetContainerItemsParameter: SimpleParameterType,
#                     version: string, metadata: boolean)
# ArrayOfIdType's inner element is NOT known from that line; the fixtures below say so explicitly.
from connectors.ebo_ews.client import EwsSchemaMismatch, Param, build_kwargs, describe_type  # noqa: E402

def _ids(name):
    return Param(name, "ArrayOfIdType", False, (Param("Id", "string", True),))


LIVE_PARAMS = {
    "GetContainerItemsIds": _ids("GetContainerItemsIds"),
    "GetContainerItemsParameter": Param("GetContainerItemsParameter", "SimpleParameterType", False,
                                        (Param("MoreDataRef", "string"),)),
    "version": Param("version", "string"), "metadata": Param("metadata", "boolean"),
}


def test_request_uses_the_wsdl_parameter_names_not_assumed_ones():
    kwargs = build_kwargs("GetContainerItems", LIVE_PARAMS, ["00/Srv", "00/Srv/a"], None)
    assert kwargs == {"version": "1.2", "GetContainerItemsIds": {"Id": ["00/Srv", "00/Srv/a"]}}
    assert "metadata" not in kwargs and "GetContainerItemsParameter" not in kwargs   # optional: left unset


def test_paging_request_carries_moredataref_in_the_declared_parameter():
    kwargs = build_kwargs("GetContainerItems", LIVE_PARAMS, ["00/Srv"], "REF")
    assert kwargs["GetContainerItemsParameter"] == {"MoreDataRef": "REF"}


def test_other_allowlisted_operations_use_their_own_live_names():
    assert build_kwargs("GetItems", {"GetItemsIds": _ids("GetItemsIds"), "version": Param("version", "string"),
                                     "metadata": Param("metadata", "boolean")}, ["11/Srv/x"], None) == \
        {"version": "1.2", "GetItemsIds": {"Id": ["11/Srv/x"]}}
    assert build_kwargs("GetEnums", {"GetEnumIds": _ids("GetEnumIds"), "version": Param("version", "string")}, ["e"], None) == \
        {"version": "1.2", "GetEnumIds": {"Id": ["e"]}}                       # note: GetEnumIds, not GetEnumsIds
    assert build_kwargs("GetWebServiceInformation", {"version": Param("version", "string")}, [], None) == {"version": "1.2"}
    assert build_kwargs("GetWebServiceInformation", {}, [], None) == {}


def test_builder_never_invents_a_structure():
    odd = Param("XIds", "ArrayOfIdType", False, (Param("A", "t"), Param("B", "t", True)))
    with pytest.raises(EwsSchemaMismatch, match="wsdl-shape"):
        build_kwargs("GetItems", {"XIds": odd}, ["a"], None)
    with pytest.raises(EwsSchemaMismatch, match="no ids parameter"):
        build_kwargs("GetItems", {"version": Param("version", "string")}, ["a"], None)
    with pytest.raises(EwsSchemaMismatch, match="MoreDataRef"):     # an operation with no paging parameter
        build_kwargs("GetItems", {"GetItemsIds": _ids("GetItemsIds")}, ["a"], "REF")


def test_describe_renders_structure_only():
    class T:  # stand-in for a zeep complex type
        attributes = []
        elements = []
    from types import SimpleNamespace as NS
    inner = NS(qname=NS(localname="IdType"), elements=[])
    arr = NS(qname=NS(localname="ArrayOfIdType"), elements=[("Id", NS(type=inner, max_occurs="unbounded"))])
    top = NS(attributes=[], elements=[("GetContainerItemsIds", NS(type=arr, max_occurs=1))])
    assert describe_type(top, 1) == ["  GetContainerItemsIds: ArrayOfIdType", "    Id: IdType [repeated]"]


def test_cli_wsdl_shape_prints_structure_only(monkeypatch, capsys):
    _env(monkeypatch)

    class FakeZeep:
        def __init__(self, config): pass
        def describe_wsdl(self): return ["GetItems", "  input:", "    GetItemsIds: ArrayOfIdType"]
    monkeypatch.setattr(cli, "ZeepEwsClient", FakeZeep)
    assert cli.main(["wsdl-shape"]) == 0
    out = capsys.readouterr().out
    assert "GetItemsIds: ArrayOfIdType" in out and PASSWORD not in out and "host.example" not in out


def _wsdl() -> str:
    """Synthetic WSDL whose operation INPUTS reproduce the live structure dump; outputs are empty stand-ins."""
    def op(name, ids, param, metadata):
        return (f'<xs:element name="{name}"><xs:complexType><xs:sequence>'
                + (f'<xs:element name="{ids}" type="tns:ArrayOfIdType" minOccurs="0"/>' if ids else "")
                + (f'<xs:element name="{param}" type="tns:SimpleParameterType" minOccurs="0"/>' if param else "")
                + '</xs:sequence><xs:attribute name="version" type="xs:string"/>'
                + ('<xs:attribute name="metadata" type="xs:boolean"/>' if metadata else "") + "</xs:complexType></xs:element>")
    ops = [("GetContainerItems", "GetContainerItemsIds", "GetContainerItemsParameter", True),
           ("GetItems", "GetItemsIds", None, True), ("GetEnums", "GetEnumIds", None, False),
           ("GetWebServiceInformation", None, None, False)]
    msgs = "".join(f'<message name="{n}In"><part name="p" element="tns:{n}"/></message>' for n, *_ in ops)
    ports = "".join(f'<operation name="{n}"><input message="tns:{n}In"/><output message="tns:O"/></operation>' for n, *_ in ops)
    binds = "".join(f'<operation name="{n}"><soap:operation soapAction="{n}"/><input><soap:body use="literal"/></input>'
                    '<output><soap:body use="literal"/></output></operation>' for n, *_ in ops)
    return ('''<?xml version="1.0"?><definitions xmlns="http://schemas.xmlsoap.org/wsdl/" xmlns:soap="http://schemas.xmlsoap.org/wsdl/soap/"
 xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:tns="urn:s" targetNamespace="urn:s"><types>
<xs:schema targetNamespace="urn:s" elementFormDefault="qualified">
<xs:complexType name="ArrayOfIdType"><xs:sequence><xs:element name="Id" type="xs:string" maxOccurs="unbounded"/></xs:sequence></xs:complexType>
<xs:complexType name="SimpleParameterType"><xs:sequence><xs:element name="MoreDataRef" type="xs:string"/></xs:sequence></xs:complexType>
''' + "".join(op(*o[:3], o[3]) for o in ops) + '''<xs:element name="Out"><xs:complexType><xs:sequence/></xs:complexType></xs:element></xs:schema></types>
''' + msgs + '<message name="O"><part name="p" element="tns:Out"/></message><portType name="PT">' + ports
            + '</portType><binding name="B" type="tns:PT"><soap:binding style="document" transport="http://schemas.xmlsoap.org/soap/http"/>'
            + binds + '</binding><service name="S"><port name="P" binding="tns:B"><soap:address location="http://placeholder.invalid/"/></port></service></definitions>')


def test_real_zeep_accepts_requests_built_for_every_allowlisted_operation(tmp_path):
    """Skipped where zeep is not installed (Core's fast suite). Inputs mirror the live wsdl-shape dump."""
    zeep = pytest.importorskip("zeep")
    from connectors.ebo_ews.client import zeep_params
    path = tmp_path / "s.wsdl"
    path.write_text(_wsdl())
    client = zeep.Client(str(path))
    service = client.create_service(next(iter(client.wsdl.bindings)), "http://127.0.0.1:1/x")
    sig = str(service._binding._operations["GetContainerItems"].input.signature())
    assert sig == ("GetContainerItemsIds: ns0:ArrayOfIdType, GetContainerItemsParameter: ns0:SimpleParameterType, "
                   "version: xsd:string, metadata: xsd:boolean")      # the string the live server reported
    for name, ref in (("GetContainerItems", None), ("GetContainerItems", "REF"), ("GetItems", None),
                      ("GetEnums", None), ("GetWebServiceInformation", None)):
        kwargs = build_kwargs(name, zeep_params(service, name), [] if name == "GetWebServiceInformation" else ["x/Srv"], ref)
        envelope = service._binding._operations[name].input.serialize(**kwargs).content   # the WSDL accepts it
        assert envelope is not None and kwargs["version"] == "1.2"
    paged = build_kwargs("GetContainerItems", zeep_params(service, "GetContainerItems"), ["00/Srv"], "REF")
    assert paged["GetContainerItemsParameter"] == {"MoreDataRef": "REF"}
    fake = ZeepEwsClient(cfg(), invoker=lambda *a: {})
    fake._zeep = (client, service)
    assert any("GetEnumIds: ArrayOfIdType" in line for line in fake.describe_wsdl())


# ----------------------------------------------------------------------------- error diagnostics (no ids/names)
def test_unrecognised_error_wording_is_a_container_error_never_a_success():
    class Odd(FakeEws):
        def get_container_items(self, ids, more_data_ref=None):
            result = super().get_container_items(ids, more_data_ref)
            return EwsResult(result.items, tuple(IdError(e.id, "UNKNOWN", "access denied for <x>") for e in result.errors)
                             + tuple(IdError(i, "UNKNOWN", "access denied for <x>") for i in ids if i == "00/Srv/Top"), None)

    conn, _ = connector(Odd())
    pages = walk(conn)
    assert not pages[-1].complete and conn.report.incomplete_reasons[disc.CONTAINER_ERROR] == 1
    assert conn.report.retries == 0 and "00/Srv/Top" not in asset_ids(pages)
    assert conn.report.error_codes == {"UNKNOWN": 1}


def _stray_client(error_id, code="TIMEOUT", pattern="timeout", extra_items=()):
    class Stray(FakeEws):
        injected = False

        def get_container_items(self, ids, more_data_ref=None):
            result = super().get_container_items(ids, more_data_ref)
            if self.injected:
                return result
            self.injected = True   # only on the first request
            return EwsResult(result.items + tuple(extra_items), (IdError(error_id, code, pattern),), None)
    return Stray()


@pytest.mark.parametrize("error_id, expected", [
    ("11/Srv/Plant/Missing", "11:child_of_requested"),         # a value item directly under a requested container, absent from its listing
    ("11/Srv/Plant/Floor1/VAV1/Mode", "11:deeper_descendant"),  # deeper under a requested container
    ("00/Other/stray", "00:unrelated")])
def test_error_for_an_id_we_did_not_request_keeps_the_real_code_and_stays_incomplete(error_id, expected):
    conn, _ = connector(_stray_client(error_id), root_id="00/Srv/Plant")   # the request is for 00/Srv/Plant
    page = conn.discover_assets()
    rep = conn.report
    assert not page.complete and rep.retries == 0
    assert rep.error_codes == {"TIMEOUT": 1}                                  # the real code, not "unattributed"
    assert dict(rep.error_relations) == {expected: 1}
    reason = disc.UNRELATED_ERROR if expected.endswith("unrelated") else disc.ITEM_ERROR
    assert rep.incomplete_reasons[reason] == 1 and rep.incomplete_reasons[disc.CONTAINER_ERROR] == 0


@pytest.mark.parametrize("error_id, expected", [
    ("00/srv/PLANT", "00:variant_of_requested"),            # case variant of the requested id
    ("00/Srv", "00:ancestor_of_requested"),
    ("00/Srv/Top", "00:sibling_of_requested"),
    ("00/Srv/Sibling", "00:sibling_of_requested")])
def test_unrelated_error_ids_are_split_into_specific_labels(error_id, expected):
    conn, _ = connector(_stray_client(error_id), root_id="00/Srv/Plant")
    conn.discover_assets()
    assert dict(conn.report.error_relations) == {expected: 1}
    tied = expected.endswith("variant_of_requested")
    assert conn.report.incomplete_reasons[disc.ITEM_ERROR if tied else disc.UNRELATED_ERROR] == 1


def test_error_for_a_container_requested_in_another_request_is_labelled():
    class Late(FakeEws):
        def get_container_items(self, ids, more_data_ref=None):
            result = super().get_container_items(ids, more_data_ref)
            if tuple(ids) == ("00/Srv/Top",):   # after Plant was requested, report an error about it
                return EwsResult(result.items, (IdError("00/Srv/Plant", "TIMEOUT", "timeout"),), None)
            if tuple(ids) == ("00/Srv/Plant",):  # Top is already known as a child of the root but not requested yet
                return EwsResult(result.items, (IdError("00/Srv/Top", "TIMEOUT", "timeout"),), None)
            return result

    conn, _ = connector(Late(), container_batch=1)
    walk(conn)
    assert conn.report.error_relations == {"00:requested_in_other_request": 1, "00:seen_as_child_not_requested": 1}


def test_error_id_that_is_also_listed_is_labelled_so():
    listed = (EwsItem("11/Srv/Plant/Mode", "Mode", "string"),)
    conn, _ = connector(_stray_client("11/Srv/Plant/Mode", extra_items=listed), root_id="00/Srv/Plant")
    conn.discover_assets()
    assert dict(conn.report.error_relations) == {"11:also_listed": 1}


def test_skipped_unattributed_items_are_counted_by_prefix_only():
    conn, _ = connector(_stray_client("00/Srv/Plant/none", extra_items=(EwsItem("11/Elsewhere/x", "x", "string"),)),
                        root_id="00/Srv/Plant")
    conn.discover_assets()
    assert conn.report.skipped["unattributed_11"] == 1 and "Elsewhere" not in json.dumps(conn.report.as_dict())


def test_error_patterns_redact_ids_numbers_and_known_names():
    from connectors.ebo_ews.client import _fingerprint
    assert _fingerprint("Item 00/Srv/Plant/AHU1 not found (code 42)") == "item <x> not found code <x>"
    shape = _fingerprint("Cannot read Plant AHU1: access denied 00/Srv/Plant 17")
    assert "00/Srv" not in shape and "17" not in shape and "access denied" in shape
    class Named(FakeEws):
        def get_container_items(self, ids, more_data_ref=None):
            result = super().get_container_items(ids, more_data_ref)
            bad = tuple(IdError(i, "UNKNOWN", _fingerprint("Cannot read AHU1 permission denied")) for i in ids if i.endswith("/Top"))
            return EwsResult(result.items, bad, None)

    conn, _ = connector(Named())
    walk(conn)
    patterns = " ".join(conn.report.error_patterns)
    assert "permission denied" in patterns and "top" not in patterns.lower() and "ahu1" not in patterns
    assert not any(x in json.dumps(conn.report.as_dict()) for x in ("Srv", "Plant", "AHU1"))


def test_cli_prints_error_codes_and_patterns_and_saves_the_report(monkeypatch, capsys, tmp_path):
    _env(monkeypatch)

    class Odd(FakeEws):
        def get_container_items(self, ids, more_data_ref=None):
            result = super().get_container_items(ids, more_data_ref)
            return EwsResult(result.items, tuple(IdError(i, "UNKNOWN", "access denied for <x>") for i in ids if i.endswith("/Top")), None)

    monkeypatch.setattr(cli, "EboEwsConnector", lambda config: EboEwsConnector(config, Odd(), sleep=lambda s: None))
    out = tmp_path / "o.json"
    assert cli.main(["discover", "--out", str(out)]) == 3
    text = capsys.readouterr().out
    assert "error results by code: unknown=1" in text and "1 x access denied for <x>" in text
    assert "container_error=1" in text and not any(x in text for x in ("Srv", "Plant", "Top"))
    saved = json.loads(out.read_text())
    assert saved["complete"] is False  # the saved file is now an inventory/1.0 snapshot; counts live in blocking_issues
    assert {"kind": "error_code", "code": "UNKNOWN", "count": 1} in saved["blocking_issues"]
