"""Phase 5 contract: BACnet/IP is just another adapter. No private pipeline, no write path, nothing BACnet in the runtime or engine."""
import ast
from pathlib import Path

import pytest

from connectors.bacnet_ip import codec, connector as bacnet_connector, constants, registration as bacnet_registration
from connectors.engine import batch as engine_batch, telemetry as engine_telemetry
from connectors.runtime.builtin import default_registry
from connectors.sdk.conformance import check_read_only

REPO = Path(__file__).resolve().parents[3]
PKG = REPO / "connectors" / "bacnet_ip"
ADAPTER_FILES = [p for p in PKG.glob("*.py") if p.name != "simulator.py"]


def _imports(path: Path) -> set[str]:
    out = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            out |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            out.add(("." * node.level) + (node.module or ""))
    return out


def test_the_adapter_never_imports_core_the_runtime_internals_or_the_simulator():
    for path in ADAPTER_FILES:
        for m in _imports(path):
            assert not (m == "app" or m.startswith("app.")), (path.name, m)
            assert m not in {".simulator", "connectors.bacnet_ip.simulator"}, (path.name, m)
        if path.name != "registration.py":
            assert not any(m.startswith("connectors.runtime") for m in _imports(path)), path.name   # only the registration binds to the runtime


def test_the_adapter_has_no_pipeline_or_core_client_of_its_own():
    forbidden_imports = {"urllib", "urllib.request", "http", "http.client", "requests", "uuid", "sqlite3", "json", "hashlib"}
    for path in ADAPTER_FILES:
        assert not (_imports(path) & forbidden_imports), (path.name, _imports(path) & forbidden_imports)
        text = path.read_text(encoding="utf-8")
        for literal in ('"record_type"', '"contract_version"', '"delivery_mode"', '"batch_id"', "/api/v1/ingest", "Authorization"):
            assert literal not in text, (path.name, literal)


def test_shared_processing_is_the_engines_own_objects():
    assert bacnet_registration.build_batches is engine_batch.build_batches
    assert bacnet_registration.normalize_readings is engine_telemetry.normalize_readings
    from connectors.bacnet_ip import mapping
    from connectors.engine import mapping as engine_mapping
    assert mapping.SiteMapping is engine_mapping.SiteMapping
    from connectors.ebo_ews import normalize
    assert normalize.NormalizeResult is engine_telemetry.NormalizeResult          # EBO uses the same normaliser, not a copy
    from connectors.reference_rest import connector as rest
    from connectors.engine import acceptance
    assert rest.require_full_acceptance is acceptance.require_full_acceptance


def _code_tokens(path: Path) -> str:
    """Identifiers and non-docstring string literals of a module, lower-cased (prose in docstrings and comments is not a branch)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docstrings = {id(n.body[0].value) for n in ast.walk(tree)
                  if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.body
                  and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            out.append(node.id)
        elif isinstance(node, ast.Attribute):
            out.append(node.attr)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.append(node.name)
        elif isinstance(node, ast.alias):
            out.append(node.name)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
            out.append(node.value)
    return " ".join(out).lower()


def test_the_runtime_and_engine_contain_no_bacnet_branch():
    for directory in ("runtime", "engine"):
        for path in (REPO / "connectors" / directory).glob("*.py"):
            if path.name == "builtin.py":
                continue
            tokens = _code_tokens(path)
            assert "bacnet" not in tokens and "bvlc" not in tokens and "apdu" not in tokens, path.name


def test_the_only_runtime_file_naming_bacnet_is_the_registration_list():
    named = {p.name for p in (REPO / "connectors" / "runtime").glob("*.py") if "bacnet" in _code_tokens(p)}
    assert named == {"builtin.py"}


def test_core_does_not_import_the_bacnet_adapter():
    for path in (REPO / "app").rglob("*.py"):
        assert not any("bacnet" in m for m in _imports(path)), path


def test_no_write_or_control_message_can_be_built():
    assert {n for n in dir(codec) if n.startswith("encode_")} == {"encode_who_is", "encode_read_property"}
    assert not any(word in n.lower() for n in dir(codec) for word in ("write", "command", "subscribe", "reinit", "acknowledge"))
    names = set(constants.PROPERTY_NAMES.values())
    assert names == {"description", "daylight-savings-status", "local-date", "local-time", "model-name", "object-identifier",
                     "object-list", "object-name", "object-type", "out-of-service", "present-value", "reliability", "status-flags",
                     "system-status", "units", "utc-offset", "vendor-identifier", "vendor-name"}      # the complete read allowlist
    assert constants.READABLE_PROPERTIES == frozenset(constants.PROPERTY_NAMES)


def test_registered_descriptor_is_read_only_and_matches_the_manifest():
    reg = default_registry().get("anzma.bacnet-ip")
    assert reg.descriptor.operation_policy == "read_only" and reg.manifest.authentication_modes == ("none",)
    assert set(reg.descriptor.capability_names) == {"discovery.assets", "discovery.points", "telemetry.current", "discovery.raw_tree"}
    assert reg.descriptor.required_config == (type(reg.descriptor.required_config[0])("device_addresses", False),)
    assert reg.descriptor.timestamps.availability == "provided" and "device's own clock" in reg.descriptor.capabilities[2].limitations[0]


def test_the_connector_passes_the_read_only_name_scan():
    from connectors.bacnet_ip.config import BacnetConfig
    c = bacnet_connector.BacnetIpConnector(BacnetConfig.from_settings({"device_addresses": "127.0.0.1:1"}))
    try:
        assert check_read_only(c, default_registry().get("anzma.bacnet-ip").descriptor) == []
    finally:
        c.close()


def test_the_engine_telemetry_module_is_protocol_neutral():
    from datetime import datetime, timezone
    from types import SimpleNamespace
    pm = SimpleNamespace(asset_external_id="a", metric_code="temperature", unit="C", source_unit="C", conversion="identity_C",
                         quality_rules={"ok": "GOOD"}, convert=lambda v: v)
    mapping = SimpleNamespace(point=lambda i: pm if i == "p" else None, origin="lab_restored_backup", digest="sha256:x")
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    R = engine_telemetry.SourceReading
    result = engine_telemetry.normalize_readings(
        [R("p", 1.5, "ok", now), R("q", 1.5, "ok", now), R("p", True, "ok", now), R("p", float("inf"), "ok", now),
         R("p", 1.5, "ok", None), R("p", 1.5, "ok", datetime(2026, 1, 1)), R("p", 1.5, "weird", now), R("p", 1.5, None, now)],
        mapping, retrieved_at=now)
    assert len(result.records) == 1 and result.read == 8
    assert dict(result.dropped) == {"unmapped": 1, "value_not_numeric": 2, "timestamp_unavailable": 1, "timestamp_zone_unknown": 1,
                                    "quality_unmapped": 2}
    assert result.records[0]["quality"] == "GOOD" and result.records[0]["observed_at"] == "2026-01-01T00:00:00Z"
