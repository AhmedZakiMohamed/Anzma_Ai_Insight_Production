"""EBO_CA_FILE / ca_file: the CA file reaches the HTTP session as ``verify``, verification stays ON, and nothing here connects anywhere."""
from __future__ import annotations

import pytest

from connectors.ebo_ews.config import ConfigError, EboConfig

ENV = {"EBO_BASE_URL": "https://ebo.example.test", "EBO_USER": "u", "EBO_PASSWORD": "p"}
PEM = "-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----\n"


def test_default_is_system_trust_with_verification_on():
    cfg = EboConfig.from_env(ENV)
    assert cfg.verify_tls is True and cfg.ca_file is None


def test_ca_file_is_read_from_the_environment_and_never_disables_verification():
    cfg = EboConfig.from_env({**ENV, "EBO_CA_FILE": " /etc/anzma-runtime/ca/ebo-demo-root-ca.pem "})
    assert cfg.ca_file == "/etc/anzma-runtime/ca/ebo-demo-root-ca.pem" and cfg.verify_tls is True
    assert EboConfig.from_env({**ENV, "EBO_CA_FILE": "  "}).ca_file is None


def test_ca_file_with_verification_off_is_refused():
    with pytest.raises(ConfigError, match="EBO_CA_FILE"):
        EboConfig.from_env({**ENV, "EBO_CA_FILE": "/x.pem", "EBO_VERIFY_TLS": "false"})
    with pytest.raises(ConfigError):
        EboConfig(base_url="https://e.test", user="u", password="p", ca_file="")


def test_instance_setting_ca_file_is_accepted_by_the_runtime_registration():
    settings = {"base_url": "https://ebo.example.test", "user": "u", "ca_file": "/etc/anzma-runtime/ca/ebo-demo-root-ca.pem"}
    from connectors.ebo_ews import registration as r
    r._validate(settings)
    assert r._config(settings, {"password": "p"}).ca_file.endswith("ebo-demo-root-ca.pem")
    with pytest.raises(ValueError):
        r._validate({**settings, "verify_tls": False})


def test_the_session_verifies_against_the_configured_ca_file(tmp_path):
    pytest.importorskip("requests"), pytest.importorskip("zeep")
    from connectors.ebo_ews.client import ZeepEwsClient
    from tests.unit.test_ebo_saved_wsdl import WSDL
    ca, wsdl = tmp_path / "ca.pem", tmp_path / "s.wsdl"
    ca.write_text(PEM), wsdl.write_text(WSDL.format(imp=""))
    client, _ = ZeepEwsClient(EboConfig(base_url="https://ebo.example.test", user="u", password="p", ca_file=str(ca)), wsdl_file=wsdl)._zeep_service()
    assert client.transport.session.verify == str(ca)
    default, _ = ZeepEwsClient(EboConfig(base_url="https://ebo.example.test", user="u", password="p"), wsdl_file=wsdl)._zeep_service()
    assert default.transport.session.verify is True


def test_a_missing_ca_file_is_a_fixed_error_without_the_path(tmp_path):
    pytest.importorskip("requests"), pytest.importorskip("zeep")
    from connectors.ebo_ews.client import EwsTransportError, ZeepEwsClient
    secret_path = str(tmp_path / "nope-secret-name.pem")
    c = ZeepEwsClient(EboConfig(base_url="https://ebo.example.test", user="u", password="p", ca_file=secret_path))
    with pytest.raises(EwsTransportError) as e:
        c.get_web_service_information()
    assert "nope-secret-name" not in str(e.value) and "CA file" in str(e.value)


def test_no_unverified_tls_anywhere_in_the_connector_code():
    import pathlib, re
    for f in pathlib.Path("connectors/ebo_ews").glob("*.py"):
        text = f.read_text()
        assert not re.search(r"verify\s*=\s*False|check_hostname\s*=\s*False|CERT_NONE|_create_unverified_context", text), f.name
