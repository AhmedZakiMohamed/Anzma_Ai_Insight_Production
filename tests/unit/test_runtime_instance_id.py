"""Opt-in instance identity for ``build()``: an adapter registered with ``instance_aware=True`` receives ``instance_id=`` (keyword);
every other adapter is built exactly as before with ``(settings, secrets)``. Stub adapters only."""
import pytest

from connectors.runtime import ConnectorRegistry, InMemorySecretStore, InstanceConfig, RuntimeEngine
from connectors.runtime.registry import AdapterRegistration, RegistryError
from tests.fixtures.runtime_stubs import StubConnector, T0, descriptor, manifest, stub_registration

SECRETS = InMemorySecretStore({"ref": "s3cret"})


def aware_registration(adapter_id="stub.aware", calls=None):
    def build(settings, secrets, *, instance_id):
        if calls is not None:
            calls.append(instance_id)
        return StubConnector(adapter_id, settings, secrets)
    return AdapterRegistration(manifest(adapter_id), descriptor(adapter_id), build, instance_aware=True)


def engine_with(*registrations):
    reg = ConnectorRegistry()
    for r in registrations:
        reg.register(r)
    return RuntimeEngine(reg, SECRETS, None, clock=lambda: T0)


def add(engine, adapter, instance_id):
    return engine.add_instance(InstanceConfig(instance_id, adapter, {"endpoint": "http://x"}, {"key": "ref"}, 60.0))


def test_an_instance_aware_adapter_receives_its_own_instance_id():
    calls = []
    engine = engine_with(aware_registration(calls=calls))
    add(engine, "stub.aware", "plant-a"), add(engine, "stub.aware", "plant-b")
    engine.test_connection("plant-a"), engine.test_connection("plant-b")
    assert sorted(calls) == ["plant-a", "plant-b"]


def test_the_id_is_the_same_after_stop_start_and_after_reset_and_a_new_runtime():
    seen = []
    for _ in range(2):                                          # a second runtime stands for a process restart with the same configuration
        engine = engine_with(aware_registration(calls=seen))
        add(engine, "stub.aware", "plant-a")
        engine.start("plant-a")
        engine.stop("plant-a")
        engine.start("plant-a")
        engine.stop("plant-a")
        engine.reset("plant-a")
        engine.start("plant-a")
    assert set(seen) == {"plant-a"} and len(seen) >= 3


def test_an_adapter_that_did_not_opt_in_is_built_with_two_arguments_exactly_as_before():
    built = []
    engine = engine_with(stub_registration(built=built))        # the shared stub: build(settings, secrets), no instance_id parameter
    add(engine, "stub.one", "i-1")
    assert engine.test_connection("i-1")["ok"] is True and len(built) == 1


def test_a_two_argument_builder_registered_without_the_flag_is_never_given_the_keyword():
    seen = {}

    def build(settings, secrets, **kwargs):                     # would accept the keyword, but the adapter did not opt in
        seen["kwargs"] = kwargs
        return StubConnector("stub.plain", settings, secrets)
    engine = engine_with(AdapterRegistration(manifest("stub.plain"), descriptor("stub.plain"), build))
    add(engine, "stub.plain", "i-1")
    engine.test_connection("i-1")
    assert seen["kwargs"] == {}


def test_the_flag_defaults_to_false_and_must_be_a_real_boolean():
    assert AdapterRegistration(manifest("stub.x"), descriptor("stub.x"), lambda s, k: None).instance_aware is False
    for bad in ("yes", 1, None):
        with pytest.raises(RegistryError):
            AdapterRegistration(manifest("stub.x"), descriptor("stub.x"), lambda s, k: None, instance_aware=bad)


def test_the_instance_id_is_not_a_setting_a_secret_or_visible_in_the_registry_description():
    engine = engine_with(aware_registration())
    add(engine, "stub.aware", "plant-a")
    for item in engine.registry.describe():
        assert "instance_id" not in item["optional_settings"] and all(f["name"] != "instance_id" for f in item["required_config"])


def test_the_same_instance_id_cannot_exist_twice_so_ids_are_unique_within_a_runtime():
    from connectors.runtime import ConfigurationError
    engine = engine_with(aware_registration())
    add(engine, "stub.aware", "plant-a")
    with pytest.raises(ConfigurationError):
        add(engine, "stub.aware", "plant-a")
