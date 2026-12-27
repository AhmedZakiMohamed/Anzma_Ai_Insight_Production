"""Phase 6 contract: MQTT is just another adapter. No private pipeline, no write path, nothing MQTT in the runtime, engine or Core."""
import ast
from pathlib import Path

from connectors.engine import batch as engine_batch, telemetry as engine_telemetry
from connectors.mqtt import codec, connector as mqtt_connector, registration as mqtt_registration
from connectors.runtime.builtin import default_registry
from connectors.sdk.conformance import check_read_only
from tests.contract.runtime.test_bacnet_contract import _code_tokens, _imports

REPO = Path(__file__).resolve().parents[3]
PKG = REPO / "connectors" / "mqtt"
ADAPTER_FILES = [p for p in PKG.glob("*.py") if p.name != "simulator.py"]


def test_the_adapter_never_imports_core_other_adapters_runtime_internals_or_the_simulator():
    for path in ADAPTER_FILES:
        for m in _imports(path):
            assert not (m == "app" or m.startswith("app.")), (path.name, m)
            assert not m.startswith(("connectors.bacnet_ip", "connectors.ebo_ews", "connectors.reference_rest")), (path.name, m)
            assert m not in {".simulator", "connectors.mqtt.simulator"}, (path.name, m)
        if path.name != "registration.py":
            assert not any(m.startswith("connectors.runtime") for m in _imports(path)), path.name


def test_the_adapter_has_no_pipeline_or_core_client_of_its_own():
    forbidden = {"urllib", "urllib.request", "http", "http.client", "requests", "uuid", "sqlite3", "subprocess", "pickle", "importlib"}
    for path in ADAPTER_FILES:
        assert not (_imports(path) & forbidden), (path.name, _imports(path) & forbidden)
        if path.name != "config.py":        # hashlib is allowed ONLY to derive the per-instance client id, never for records or batches
            assert "hashlib" not in _imports(path), path.name
        text = path.read_text(encoding="utf-8")
        for literal in ('"record_type"', '"contract_version"', '"delivery_mode"', '"batch_id"', "/api/v1/ingest", "Authorization", "eval(", "exec("):
            assert literal not in text, (path.name, literal)


def test_shared_processing_is_the_engines_own_objects():
    assert mqtt_registration.build_batches is engine_batch.build_batches
    assert mqtt_registration.normalize_readings is engine_telemetry.normalize_readings
    from connectors.engine import mapping as engine_mapping
    from connectors.mqtt import mapping
    assert mapping.SiteMapping is engine_mapping.SiteMapping


def test_the_runtime_engine_and_core_contain_no_mqtt_branch():
    for directory in ("runtime", "engine"):
        for path in (REPO / "connectors" / directory).glob("*.py"):
            if path.name != "builtin.py":
                assert "mqtt" not in _code_tokens(path), path.name
    assert {p.name for p in (REPO / "connectors" / "runtime").glob("*.py") if "mqtt" in _code_tokens(p)} == {"builtin.py"}
    for path in (REPO / "app").rglob("*.py"):
        assert not any("mqtt" in m for m in _imports(path)), path


def test_no_publish_or_control_packet_can_be_built():
    assert {n for n in dir(codec) if n.startswith("encode_")} == {"encode_connect", "encode_subscribe", "encode_puback"}
    assert not any(n.upper() == "PUBLISH_PACKET" or "unsubscribe" in n.lower() for n in dir(codec))


def test_registered_descriptor_is_read_only_secret_safe_and_matches_the_manifest():
    reg = default_registry().get("anzma.mqtt")
    assert reg.descriptor.operation_policy == "read_only" and reg.descriptor.capability_names == ("telemetry.current", "discovery.raw_tree", "discovery.points")
    assert {(f.name, f.secret) for f in reg.descriptor.required_config} == {("broker", False), ("username", False), ("password", True)}
    assert reg.descriptor.timestamps.source == "source_system" and reg.descriptor.quality.availability == "unknown"
    assert "tls" in reg.optional_settings and "password" not in reg.optional_settings


def test_the_connector_passes_the_read_only_name_scan():
    from connectors.mqtt.config import MqttConfig
    c = mqtt_connector.MqttConnector(MqttConfig.from_settings({"broker": "127.0.0.1:1", "username": "u"}), "pw")
    assert check_read_only(c, default_registry().get("anzma.mqtt").descriptor) == []
