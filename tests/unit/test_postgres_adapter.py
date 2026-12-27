"""PostgreSQL asset-list connector (two client-made views) against a fake database connection: no server, no driver call."""
from __future__ import annotations

import socket
import ssl

import pytest

from connectors.postgres.connector import (MAX_NODES, NODES_SQL, POINTS_SQL, PostgresConfig, PostgresConnector)
from connectors.postgres.registration import registration
from connectors.runtime.config import ConfigurationError, InstanceConfig, validate_instance_config
from connectors.runtime.discovery import Discoverer
from connectors.sdk import ConnectorFailure, ErrorCategory
from connectors.sdk.capabilities import DISCOVERY_POINTS, DISCOVERY_RAW_TREE
from connectors.sdk.conformance import assert_conforms

PASSWORD = "s3cret-db-pass"
DRIVER_TEXT = 'connection to server at "10.0.0.5", user "anzma_ro" failed'
SETTINGS = {"host": "10.0.0.5", "database": "bms", "user": "anzma_ro"}
BEGIN = "BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY"


def node(eid, parent=None, role="device", name=None, system=None, category=None, safety=None, number=None, vendor=None):
    return (eid, parent, role, name, system, category, safety, number, vendor)


NODES = [node("b1", role="building", name="Tower", number="1"),
         node("f3", "b1", "floor", "Third", number=3),
         node("ahu-1", "f3", "device", "AHU 1", "Air handling", "HVAC", False, None, "Acme")]
POINTS = [("p1", "ahu-1", "Supply temp", "number", "degC"), ("p2", "ahu-1", None, None, "")]


class DriverError(Exception):
    def __init__(self, text=DRIVER_TEXT, sqlstate=None):
        super().__init__(text)
        self.sqlstate = sqlstate


class FakeDb:
    def __init__(self, nodes=NODES, points=POINTS, fail=None, connect_fail=None):
        self.nodes, self.points, self.fail, self.connect_fail = nodes, points, fail or {}, connect_fail
        self.params, self.sql, self.opened, self.closed = [], [], 0, 0

    def connect(self, **params):
        self.params.append(params)
        if self.connect_fail:
            raise self.connect_fail
        self.opened += 1
        return self

    def execute(self, sql):
        self.sql.append(sql)
        if sql in self.fail:
            raise self.fail[sql]
        rows = self.nodes if "anzma_nodes" in sql else self.points if "anzma_points" in sql else []
        if sql.endswith("LIMIT 0"):
            rows = []
        return type("Cursor", (), {"fetchall": lambda _self: list(rows)})()

    def close(self):
        self.closed += 1


def make(db=None, **settings):
    db = db or FakeDb()
    return PostgresConnector(PostgresConfig.from_settings({**SETTINGS, **settings}), PASSWORD, db.connect), db


def leaks(exc):
    text = f"{exc!r} {exc} {getattr(exc, 'diagnostics', '')} {exc.__context__!r} {exc.__cause__!r}"
    return any(s in text for s in (PASSWORD, "10.0.0.5", "anzma_ro", "connection to server"))


def test_labels_are_copied_as_the_views_state_them():
    connector, _ = make()
    page = connector.discover_nodes()
    by_id = {n.external_id: n for n in page.items}
    ahu = by_id["ahu-1"]
    assert (ahu.role, ahu.asset_type, ahu.name, ahu.parent_external_id, ahu.system, ahu.category, ahu.safety, ahu.number, ahu.vendor) == (
        "device", "device", "AHU 1", "f3", "Air handling", "HVAC", False, None, "Acme")
    assert by_id["f3"].number == "3" and by_id["b1"].number == "1"
    assert ahu.holds_points and not by_id["f3"].holds_points
    assert page.complete and page.next_cursor is None
    points = connector.discover_points("ahu-1")
    assert [(p.external_id, p.data_type, p.name, p.unit) for p in points.items] == [
        ("p1", "number", "Supply temp", "degC"), ("p2", "unknown", None, None)]


def test_nothing_is_guessed():
    connector, _ = make(FakeDb(nodes=[node("a", role=None), node("b", role="Floor", category="hvac"), node("c", role="", system="  ")],
                               points=[]))
    items = connector.discover_nodes().items
    assert [(n.role, n.category, n.system, n.number, n.safety) for n in items] == [("other", None, None, None, None)] * 3


def test_only_the_fixed_selects_run_in_a_read_only_transaction():
    connector, db = make()
    connector.discover_nodes(limit=1)
    connector.discover_nodes(cursor="1", limit=1)
    connector.discover_points("ahu-1")
    assert db.sql == [BEGIN, NODES_SQL, POINTS_SQL]              # read once, paged from memory
    assert db.opened == db.closed == 1
    params = db.params[0]
    assert "default_transaction_read_only=on" in params["options"] and "statement_timeout=30000" in params["options"]
    assert params["autocommit"] and params["connect_timeout"] == 10


def test_the_database_cuts_every_text_column_so_a_huge_cell_never_arrives():
    """129 is one over the longest text kept, so a cut value is still recognised as too long and its row skipped."""
    assert NODES_SQL == ("SELECT left(external_id::text,129), left(parent_id::text,129), left(role::text,129), left(name::text,129), "
                         "left(system::text,129), left(category::text,129), safety, left(number::text,129), left(vendor::text,129) "
                         "FROM anzma_nodes LIMIT 50001")
    assert POINTS_SQL == ("SELECT left(external_id::text,129), left(node_id::text,129), left(name::text,129), "
                          "left(data_type::text,129), left(unit::text,129) FROM anzma_points LIMIT 200001")


def test_tls_verifies_certificate_and_host_name_and_connects_to_the_checked_address(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("10.1.2.3", 5432))])
    monkeypatch.setattr(ssl, "get_default_verify_paths", lambda: type("Paths", (), {"cafile": None})())
    connector, db = make(host="db.site.example")
    assert connector.test_connection().ok
    params = db.params[0]
    assert (params["host"], params["hostaddr"], params["sslmode"], params["sslrootcert"]) == (
        "db.site.example", "10.1.2.3", "verify-full", "/etc/ssl/certs/ca-certificates.crt")
    make(db, ca_file="/etc/anzma-runtime/ca.pem")[0].test_connection()
    assert db.params[-1]["sslrootcert"] == "/etc/anzma-runtime/ca.pem"
    make(db, tls=False, allow_cleartext=True)[0].test_connection()
    assert db.params[-1]["sslmode"] == "disable"


@pytest.mark.parametrize("address,extra", [("169.254.169.254", {}), ("0.0.0.0", {}), ("224.0.0.1", {}),
                                           ("8.8.8.8", {"tls": False, "allow_cleartext": True})])
def test_blocked_addresses_are_refused_before_any_connection(monkeypatch, address, extra):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("10.0.0.9", 5432)), (2, 1, 6, "", (address, 5432))])
    connector, db = make(host="db.site.example", **extra)
    with pytest.raises(ConnectorFailure) as caught:
        connector.discover_nodes()
    assert caught.value.category is ErrorCategory.CONNECTION and db.params == []


@pytest.mark.parametrize("bad", [
    {"host": "/var/run/postgresql"}, {"host": "a.example,b.example"}, {"host": "@abstract"}, {"host": ""}, {"host": "a b"},
    {"database": "postgresql://u:p@h/db"}, {"database": "host=evil"}, {"database": ""}, {"user": ""}, {"port": 0}, {"port": "x"},
    {"tls": False}, {"timeout_seconds": 0}, {"tls": "yes"}])
def test_bad_settings_are_refused(bad):
    with pytest.raises(ValueError):
        PostgresConfig.from_settings({**SETTINGS, **bad})


def test_a_connection_string_is_not_a_setting_and_the_password_is_a_secret_reference():
    reg = registration()
    ok = InstanceConfig("db1", reg.adapter_id, dict(SETTINGS), {"password": "db1-password"})
    validate_instance_config(ok, reg)
    for bad in ({**SETTINGS, "dsn": "postgresql://h/db"}, {**SETTINGS, "password": "x"}, {**SETTINGS, "host": "/tmp"}):
        with pytest.raises(ConfigurationError):
            validate_instance_config(InstanceConfig("db1", reg.adapter_id, bad, {"password": "db1-password"}), reg)


def test_bad_rows_are_skipped_and_the_listing_says_incomplete():
    nodes = [node("ok", role="device"), node("x" * 129), node("bad\ntext"), node("n", name="a\x00b"), node(None), node("  "),
             node("s", safety="yes"), node("num", number=3.5), node("dup"), node("dup"), node("long", system="y" * 129),
             node("orphan", "nowhere"), node("self", "self"), node("c1", "c2"), node("c2", "c1"), node("under", "c1"), ("short",)]
    points = [("p", "ok", "number", None, None), ("q", "dup", "number", None, None), ("r", "gone", "number", None, None),
              ("z" * 129, "ok", "number", None, None), ("d", "ok", "number", None, None), ("d", "ok", "number", None, None)]
    connector, _ = make(FakeDb(nodes=nodes, points=points))
    page = connector.discover_nodes()
    parents = {n.external_id: n.parent_external_id for n in page.items}
    assert parents == {"ok": None, "orphan": None, "self": None, "c1": None, "c2": None, "under": "c1"}
    assert not page.complete
    assert [p.external_id for p in connector.discover_points("ok").items] == ["p"]


def test_a_dangling_parent_alone_marks_the_listing_incomplete():
    connector, _ = make(FakeDb(nodes=[node("a", "nowhere")], points=[]))
    assert not connector.discover_nodes().complete


def test_a_point_naming_an_unlisted_node_alone_marks_the_listing_incomplete():
    connector, _ = make(FakeDb(nodes=[node("a")], points=[("p", "gone", "number", None, None)]))
    assert not connector.discover_nodes().complete


def test_more_rows_than_the_cap_is_refused_not_cut():
    connector, _ = make(FakeDb(nodes=[node(str(i)) for i in range(MAX_NODES + 1)]))
    with pytest.raises(ConnectorFailure) as caught:
        connector.discover_nodes()
    assert caught.value.category is ErrorCategory.INVALID_SOURCE_DATA


@pytest.mark.parametrize("db,category", [
    (FakeDb(fail={NODES_SQL: DriverError(sqlstate="42P01")}), ErrorCategory.PROTOCOL),       # missing view
    (FakeDb(fail={POINTS_SQL: DriverError(sqlstate="42703")}), ErrorCategory.PROTOCOL),      # missing column
    (FakeDb(fail={NODES_SQL: DriverError(sqlstate="42501")}), ErrorCategory.AUTHORIZATION),
    (FakeDb(fail={NODES_SQL: DriverError(sqlstate="57014")}), ErrorCategory.TIMEOUT),
    (FakeDb(connect_fail=DriverError('FATAL: password authentication failed for user "anzma_ro"')), ErrorCategory.AUTHENTICATION),
    (FakeDb(connect_fail=DriverError()), ErrorCategory.CONNECTION),
    (FakeDb(connect_fail=DriverError("connection timeout expired " + PASSWORD)), ErrorCategory.TIMEOUT),
])
def test_errors_are_fixed_categories_without_driver_text_and_never_an_empty_tree(db, category):
    connector, _ = make(db)
    with pytest.raises(ConnectorFailure) as caught:
        connector.discover_nodes()
    assert caught.value.category is category
    assert not leaks(caught.value)
    assert db.closed == db.opened


def test_test_connection_and_health_prove_both_views_without_reading_rows():
    connector, db = make()
    assert connector.test_connection().ok and connector.health().status == "CONNECTED"
    assert db.sql[:3] == [BEGIN, NODES_SQL.replace("50001", "0"), POINTS_SQL.replace("200001", "0")]
    broken, _ = make(FakeDb(fail={POINTS_SQL.replace("200001", "0"): DriverError(sqlstate="42P01")}))
    result = broken.test_connection()
    assert not result.ok and result.error_code == "PROTOCOL" and "anzma_ro" not in result.message
    assert broken.health().status == "DISCONNECTED"
    assert PASSWORD not in repr(connector) and "10.0.0.5" not in repr(PostgresConfig.from_settings(SETTINGS))


def test_the_adapter_conforms_to_the_sdk():
    reg = registration()
    connector, _ = make()
    broken, _ = make(FakeDb(connect_fail=DriverError()))
    with pytest.raises(ConnectorFailure) as caught:
        broken.discover_nodes()
    assert_conforms(connector, reg.manifest, reg.descriptor, secrets=(PASSWORD,),
                    probes={DISCOVERY_RAW_TREE: connector.discover_nodes, DISCOVERY_POINTS: lambda: connector.discover_points("ahu-1")},
                    error_cases={"unreachable": (caught.value, ErrorCategory.CONNECTION)})


def test_the_runtime_walk_builds_a_labelled_snapshot():
    connector, _ = make()
    reg = registration()
    config = InstanceConfig("db1", reg.adapter_id, dict(SETTINGS), {"password": "r"}, source_code="client-db")
    snapshot = Discoverer(sleep=lambda s: None)._walk(reg, config, connector, lambda: False)
    assert snapshot["contract_version"] == "inventory/1.3" and snapshot["complete"]
    assert len(snapshot["assets"]) == 3 and len(snapshot["points"]) == 2
