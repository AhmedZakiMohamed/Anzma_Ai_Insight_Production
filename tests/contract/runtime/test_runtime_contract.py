"""Phase 4 contract: layering (Adapters -> runtime -> Core APIs), read-only, and Core ingestion 1.0 preserved. Static checks only."""
import ast
import json
from pathlib import Path

import pytest

from connectors.engine.batch import CONTRACT_VERSION, envelope
from connectors.runtime import HttpCoreSink, builtin
from connectors.runtime.builtin import default_registry
from connectors.sdk import ConnectorFailure, ErrorCategory
from connectors.sdk.conformance import check_read_only

REPO = Path(__file__).resolve().parents[3]
RUNTIME = REPO / "connectors" / "runtime"
# The ONLY Core file that still imports connector code. It is not wired into the app (see test below); its removal is decision O3.
LEGACY_CORE_IMPORTER = "app/api/connector_management_api.py"


def _imports(path: Path) -> set[str]:
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            found.add(("." * node.level) + (node.module or ""))
    return found


def test_runtime_never_imports_core():
    for path in RUNTIME.glob("*.py"):
        assert not any(m == "app" or m.startswith("app.") for m in _imports(path)), path.name


def test_runtime_names_no_adapter_except_the_builtin_registration_list():
    for path in RUNTIME.glob("*.py"):
        if path.name == "builtin.py":
            continue
        text = path.read_text(encoding="utf-8").lower()
        assert not any(m.startswith(("connectors.ebo_ews", "connectors.reference_rest", "connectors.bacnet_ip", "connectors.mqtt")) for m in _imports(path)), path.name
        for word in ("ebo", "reference_rest", "reference-rest", "ews", "soap", "bacnet", "mqtt"):
            assert word not in text, f"{path.name} mentions an adapter-specific term: {word}"


def test_core_does_not_import_adapter_implementations_beyond_the_known_legacy_file():
    offenders = {}
    for path in (REPO / "app").rglob("*.py"):
        bad = {m for m in _imports(path) if m == "connectors" or m.startswith("connectors.")}
        if bad:
            offenders[path.relative_to(REPO).as_posix()] = bad
    assert set(offenders) <= {LEGACY_CORE_IMPORTER}, offenders
    assert not any(m.startswith("connectors.runtime") or m.startswith("connectors.ebo_ews") for v in offenders.values() for m in v)


def test_the_legacy_core_importer_is_not_wired_into_the_app():
    wiring = [p for p in (REPO / "app").rglob("*.py") if p.as_posix() != (REPO / LEGACY_CORE_IMPORTER).as_posix()]
    for path in wiring:
        assert not any("connector_management_api" in m for m in _imports(path)), path.name


def test_adding_a_protocol_needs_registration_only():
    """A brand-new adapter registers and runs without any runtime change (the runtime package is not edited by this test)."""
    from connectors.runtime import ConnectorRegistry
    from tests.fixtures.runtime_stubs import stub_registration
    registry = default_registry()
    before = registry.adapter_ids()
    registry.register(stub_registration("acme.new-protocol"))
    assert registry.adapter_ids() == tuple(sorted(before + ("acme.new-protocol",)))
    assert isinstance(registry, ConnectorRegistry)
    assert callable(builtin.default_registry)


def test_registry_has_no_dynamic_loading_surface():
    source = "".join(p.read_text(encoding="utf-8") for p in RUNTIME.glob("*.py"))
    for forbidden in ("importlib", "__import__", "exec(", "eval(", "pkgutil", "entry_points", "subprocess", "os.system", "pickle"):
        assert forbidden not in source, forbidden


@pytest.mark.parametrize("adapter_id", ["anzma.ebo-ews", "anzma.reference-rest"])
def test_every_shipped_adapter_is_read_only_by_descriptor_and_by_name_scan(adapter_id):
    registration = default_registry().get(adapter_id)
    assert registration.descriptor.operation_policy == "read_only"
    if adapter_id == "anzma.reference-rest":
        from connectors.reference_rest.connector import ReferenceRESTConnector
        adapter = ReferenceRESTConnector("http://127.0.0.1:1", "t")
    else:
        from connectors.ebo_ews.connector import EboEwsConnector
        from connectors.ebo_ews.config import EboConfig
        adapter = EboEwsConnector(EboConfig("https://ebo.example", "u", "p"), client=object())
    # set_diagnostics only attaches a passive local recorder (reviewed in test_ebo_phase3); nothing else is exempted
    assert check_read_only(adapter, registration.descriptor, allow=("set_diagnostics",)) == []


def test_no_runtime_public_operation_is_a_write_or_control_verb():
    from connectors.runtime import RuntimeEngine, Instance
    allowed_verbs = {"add_instance", "remove_instance", "test_connection", "start", "stop", "reset", "health", "status",
                     "statuses", "tick", "run_scheduler", "shutdown", "initialize", "claim", "execute",
                     "persistable", "restore"}    # P7-1: local state bookkeeping only (what survives a restart); no source is contacted
    for cls in (RuntimeEngine, Instance):
        public = {n for n in dir(cls) if not n.startswith("_") and callable(getattr(cls, n))}
        assert public <= allowed_verbs, public - allowed_verbs


# ---- Core ingestion contract 1.0 is preserved and enforced at the Core boundary
def test_envelope_is_still_ingestion_1_0_and_the_sink_refuses_anything_else():
    assert CONTRACT_VERSION == "1.0"
    assert list(envelope(batch_id="b", sent_at="t", source={}, building_code="B", delivery_mode="LIVE", records=[])) == [
        "contract_version", "batch_id", "sent_at", "source", "building_code", "delivery_mode", "records"]
    sink = HttpCoreSink("https://core.example", "key-123456")
    for bad in ({"contract_version": "2.0"}, {}, "not a mapping"):
        with pytest.raises(ConnectorFailure) as caught:
            sink.submit(bad)
        assert caught.value.category == ErrorCategory.CORE_REJECTED


@pytest.mark.parametrize("url", ["ftp://core", "http://core.example", "https://u:p@core.example", "https://core.example/x",
                                 "https://core.example?q=1", ""])
def test_sink_requires_a_plain_https_origin_outside_loopback(url):
    with pytest.raises(ValueError):
        HttpCoreSink(url, "key-123456")


def test_sink_requires_a_key_and_hides_it():
    with pytest.raises(ValueError):
        HttpCoreSink("https://core.example", " ")
    assert "key-123456" not in repr(HttpCoreSink("https://core.example", "key-123456"))


def test_descriptor_files_of_shipped_adapters_are_unchanged_in_shape():
    for adapter in ("ebo_ews", "reference_rest"):
        doc = json.loads((REPO / "connectors" / adapter / "descriptor.json").read_text(encoding="utf-8"))
        assert doc["descriptor_contract"] == "adapter-descriptor/1.0" and doc["operation_policy"] == "read_only"
