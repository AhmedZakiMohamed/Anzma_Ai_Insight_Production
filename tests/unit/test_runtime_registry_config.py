"""Phase 4: connector registry and instance configuration."""
import pytest

from connectors.runtime import (AdapterRegistration, ConfigurationError, ConnectorRegistry, EnvSecretStore, InMemorySecretStore,
                                InstanceConfig, RegistryError, UnknownAdapter, validate_instance_config)
from connectors.runtime.builtin import default_registry
from connectors.runtime.config import resolve_secrets

from tests.fixtures.runtime_stubs import descriptor, manifest, stub_registration


def cfg(**kw):
    base = dict(instance_id="i-1", adapter_id="stub.one", settings={"endpoint": "http://x"}, secret_refs={"key": "ref1"})
    base.update(kw)
    return InstanceConfig(**base)


# ---- registry
def test_registers_several_adapter_types_and_discovers_them_from_descriptors():
    reg = ConnectorRegistry()
    reg.register(stub_registration("stub.one"))
    reg.register(stub_registration("stub.two"))
    assert reg.adapter_ids() == ("stub.one", "stub.two") and "stub.one" in reg
    found = {d["adapter_id"]: d for d in reg.describe()}
    assert found["stub.two"]["capabilities"] == ["events.history"] and found["stub.two"]["supports_sync"] is False
    assert found["stub.one"]["required_config"] == [{"name": "endpoint", "secret": False}, {"name": "key", "secret": True}]


def test_duplicate_and_unknown_adapters_are_refused():
    reg = ConnectorRegistry()
    reg.register(stub_registration())
    with pytest.raises(RegistryError):
        reg.register(stub_registration())
    with pytest.raises(UnknownAdapter):
        reg.get("nope")
    with pytest.raises(RegistryError):
        reg.register("anzma.reference-rest")          # only an AdapterRegistration, never a name to import


def test_descriptor_must_match_manifest_and_stay_read_only():
    with pytest.raises(RegistryError):
        AdapterRegistration(manifest("stub.one"), descriptor("stub.other"), lambda s, k: None)
    with pytest.raises(RegistryError):
        AdapterRegistration(manifest("stub.one"), descriptor("stub.one", capabilities=("discovery.assets",)), lambda s, k: None)
    with pytest.raises(RegistryError):                # an optional setting may not be a credential
        AdapterRegistration(manifest("stub.one"), descriptor("stub.one"), lambda s, k: None, optional_settings=("api_token",))


def test_builtin_registry_holds_the_shipped_adapters_and_no_write_capability():
    reg = default_registry()
    assert reg.adapter_ids() == ("anzma.bacnet-ip", "anzma.ebo-ews", "anzma.mqtt", "anzma.postgres", "anzma.reference-rest")
    for item in reg.describe():
        assert item["operation_policy"] == "read_only"


def test_from_files_loads_manifest_and_descriptor(tmp_path):
    import shutil
    from connectors import reference_rest
    src = __import__("pathlib").Path(reference_rest.__file__).parent
    for name in ("manifest.json", "descriptor.json"):
        shutil.copy(src / name, tmp_path / name)
    r = AdapterRegistration.from_files(tmp_path, build=lambda s, k: None)
    assert r.adapter_id == "anzma.reference-rest"
    (tmp_path / "descriptor.json").write_text("{}")
    with pytest.raises(RegistryError):
        AdapterRegistration.from_files(tmp_path, build=lambda s, k: None)


# ---- configuration
def test_valid_config_passes_and_repr_shows_no_settings():
    reg = stub_registration()
    validate_instance_config(cfg(settings={"endpoint": "http://x", "interval_hint": 3}), reg)
    assert "http://x" not in repr(cfg()) and "ref1" not in repr(cfg())


@pytest.mark.parametrize("kw,fragment", [
    (dict(settings={}), "missing required setting"),
    (dict(secret_refs={}), "missing secret reference"),
    (dict(settings={"endpoint": "x", "key": "hunter2"}), "credential"),
    (dict(settings={"endpoint": "x", "api_token": "t"}), "credential"),
    (dict(settings={"endpoint": "x", "surprise": 1}), "not defined"),
    (dict(settings={"endpoint": ["x"]}), "string, number or boolean"),
    (dict(secret_refs={"key": "r", "endpoint": "r2"}), "not a secret field"),
    (dict(secret_refs={"key": "bad ref!"}), "valid reference"),
    (dict(instance_id="Bad ID"), "instance_id"),
    (dict(interval_seconds=0), "interval_seconds"),
    (dict(interval_seconds=True), "interval_seconds"),
    (dict(max_consecutive_failures=0), "max_consecutive_failures"),
    (dict(adapter_id="stub.two"), "does not match"),
])
def test_invalid_config_is_refused(kw, fragment):
    with pytest.raises(ConfigurationError, match=fragment):
        validate_instance_config(cfg(**kw), stub_registration())


def test_a_settings_value_is_never_in_the_error():
    with pytest.raises(ConfigurationError) as caught:
        validate_instance_config(cfg(settings={"endpoint": "x", "key": "hunter2-value"}), stub_registration())
    assert "hunter2-value" not in str(caught.value)


def test_secrets_resolve_through_a_store_and_missing_ones_fail_closed(monkeypatch):
    assert resolve_secrets(cfg(), InMemorySecretStore({"ref1": "s3cret"})) == {"key": "s3cret"}
    with pytest.raises(ConfigurationError):
        resolve_secrets(cfg(), InMemorySecretStore({}))
    with pytest.raises(ConfigurationError):
        resolve_secrets(cfg(), InMemorySecretStore({"ref1": ""}))
    env = EnvSecretStore({"ANZMA_SECRET_REF1": "from-env"})
    assert resolve_secrets(cfg(), env) == {"key": "from-env"} and "from-env" not in repr(env)
    with pytest.raises(ConfigurationError):
        resolve_secrets(cfg(), EnvSecretStore({}))


def test_two_instances_of_one_adapter_have_independent_configuration():
    reg = stub_registration()
    a, b = cfg(instance_id="a"), cfg(instance_id="b", settings={"endpoint": "http://other"}, secret_refs={"key": "ref2"})
    validate_instance_config(a, reg)
    validate_instance_config(b, reg)
    assert a.settings != b.settings and a.secret_refs != b.secret_refs


def test_shipped_adapters_validate_their_own_settings():
    reg = default_registry()
    rest, ebo = reg.get("anzma.reference-rest"), reg.get("anzma.ebo-ews")
    ok = InstanceConfig("r1", rest.adapter_id, {"base_url": "https://src.example"}, {"token": "t"})
    validate_instance_config(ok, rest)
    for bad in ({"base_url": "http://src.example"},                      # HTTP outside loopback
                {"base_url": "https://src.example", "source_code": "S"}):  # sync keys must come together
        with pytest.raises(ConfigurationError):
            validate_instance_config(InstanceConfig("r1", rest.adapter_id, bad, {"token": "t"}), rest)
    validate_instance_config(InstanceConfig("e1", ebo.adapter_id, {"base_url": "https://ebo.example", "user": "u"},
                                            {"password": "p"}), ebo)
    with pytest.raises(ConfigurationError):
        validate_instance_config(InstanceConfig("e1", ebo.adapter_id, {"base_url": "https://ebo.example", "user": "u",
                                                                       "container_batch": 999}, {"password": "p"}), ebo)
