"""Discovery over the private TLS operator endpoint: the REAL runtime operator server, Core's REAL gateway, throwaway certificates.
Loopback only (no Docker, no vendor system). Also pins the merged topology and that a discovery token reaches no other route."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from app.boxes.config.impl.settings import load_discovery_settings
from app.boxes.discovery.errors import GatewayError
from app.boxes.discovery.impl.gateway import HttpConnectorGateway
from connectors.runtime import healthcheck
from connectors.runtime.operator_api import CONNECTION_TEST_PATH, OperatorServer, build_tls_context
from tests.fixtures.service_support import TOKEN, make_tls_material
from tests.unit.test_runtime_discovery_route import DTOKEN, FakeService, one, post

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def tls(tmp_path_factory):
    return make_tls_material(tmp_path_factory.mktemp("discovery-tls"))


@pytest.fixture(scope="module")
def other_ca(tmp_path_factory):
    return make_tls_material(tmp_path_factory.mktemp("discovery-other-ca"))


@pytest.fixture
def server(tls):
    srv = OperatorServer(FakeService(), TOKEN, "127.0.0.1", 0, context=build_tls_context(tls["server.pem"], tls["server.key"]),
                         discovery_token=DTOKEN)
    srv.start()
    yield srv
    srv.stop()


def gateway(tmp_path, url, ca_file, token=DTOKEN):
    path = tmp_path / "discovery_token"
    path.write_text(token)
    env = {"ANZMA_DISCOVERY_RUNTIME_URL": url, "ANZMA_DISCOVERY_TOKEN_FILE": str(path), "ANZMA_RUNTIME_OPERATOR_CA_FILE": str(ca_file)}
    return HttpConnectorGateway(load_discovery_settings(env))


def failure(call) -> str:
    with pytest.raises(GatewayError) as err:
        call()
    return err.value.code


def test_discovery_succeeds_over_tls_with_the_private_ca(server, tls, tmp_path):
    client = gateway(tmp_path, f"https://localhost:{server.port}", tls["ca.pem"])
    assert client.discover("site-a") == {"assets": []} and client.runtime_started_at() is not None


@pytest.mark.parametrize("ca", ["untrusted", "none", "missing"])
def test_an_unverifiable_certificate_is_refused(server, other_ca, tmp_path, ca):
    ca_file = {"untrusted": other_ca["ca.pem"], "none": "", "missing": tmp_path / "absent.pem"}[ca]
    assert failure(lambda: gateway(tmp_path, f"https://localhost:{server.port}", ca_file).discover("site-a")) == "TLS_FAILED"


@pytest.fixture
def deployed(tmp_path_factory):
    """A server using the certificate the deployment script really issues: it names ``connector-runtime`` only."""
    out = tmp_path_factory.mktemp("operator-tls")
    subprocess.run(["bash", str(ROOT / "scripts" / "make_operator_tls.sh"), str(out)], check=True, capture_output=True)
    material = {"cert": str(out / "runtime" / "server.pem"), "key": str(out / "runtime" / "server.key"), "ca": str(out / "core" / "ca.pem")}
    srv = OperatorServer(FakeService(), TOKEN, "127.0.0.1", 0, context=build_tls_context(material["cert"], material["key"]),
                         discovery_token=DTOKEN)
    srv.start()
    yield srv, material
    srv.stop()


def test_a_certificate_for_another_name_is_refused(deployed, tmp_path):
    srv, material = deployed
    assert failure(lambda: gateway(tmp_path, f"https://localhost:{srv.port}", material["ca"]).discover("site-a")) == "TLS_FAILED"


def test_the_health_check_accepts_the_deployed_certificate_under_its_service_name(deployed):
    srv, material = deployed
    env = {"ANZMA_RUNTIME_PORT": str(srv.port), "ANZMA_OPERATOR_TLS_CERT_FILE": material["cert"]}
    assert healthcheck.main(env) == 0


def test_a_wrong_token_is_refused(server, tls, tmp_path):
    client = gateway(tmp_path, f"https://localhost:{server.port}", tls["ca.pem"], token="w" * 40)
    assert failure(lambda: client.discover("site-a")) == "AUTH_FAILED"


def test_plain_http_beyond_loopback_is_still_refused():
    with pytest.raises(Exception, match="https"):
        load_discovery_settings({"ANZMA_DISCOVERY_RUNTIME_URL": "http://connector-runtime:18113", "ANZMA_DISCOVERY_TOKEN_FILE": "x"})


def test_a_discovery_token_cannot_run_a_connection_test():
    srv = OperatorServer(FakeService(), TOKEN, "127.0.0.1", 0, discovery_token=DTOKEN)
    srv.start()
    try:
        status, _, body = one(post(srv, path=CONNECTION_TEST_PATH, token=DTOKEN, body=b"{}"))
        assert status == 403 and body["detail"]["code"] == "TOKEN_SCOPE_DENIED"
    finally:
        srv.stop()


def test_the_health_check_verifies_the_certificate(server, tls, other_ca):
    env = {"ANZMA_RUNTIME_PORT": str(server.port), "ANZMA_OPERATOR_TLS_CERT_FILE": tls["server.pem"],
           "ANZMA_RUNTIME_TLS_SERVER_NAME": "localhost"}
    assert healthcheck.main(env) == 0
    assert healthcheck.main({**env, "ANZMA_OPERATOR_TLS_CERT_FILE": other_ca["server.pem"]}) == 1
    assert healthcheck.main({**env, "ANZMA_RUNTIME_TLS_SERVER_NAME": "another-host"}) == 1


def test_compose_keeps_the_runtime_on_the_private_network_and_never_skips_verification():
    compose = (ROOT / "deploy" / "compose" / "docker-compose.yml").read_text(encoding="utf-8")
    service = re.search(r"(?ms)^  connector-runtime:\n(.*?)^  \S", compose).group(1)
    assert not re.search(r"(?m)^\s+network_mode:", service) and "networks: [default, operator]" in service
    api = re.search(r"(?ms)^  api:\n(.*?)^  \S", compose).group(1)
    assert "networks: [default, operator]" in api and "/run/anzma-discovery/discovery_token:ro" in api and "/etc/anzma/operator-ca:ro" in api
    for path in (ROOT / "deploy" / "compose" / "docker-compose.yml", ROOT / "connectors" / "runtime" / "Dockerfile"):
        assert "_create_unverified_context" not in path.read_text(encoding="utf-8"), path.name
