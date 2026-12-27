"""Core -> connector runtime operator wiring (Problem 2): the REAL runtime operator server over TLS, called by Core's REAL ``_ask_runtime``.

Unit/loopback level only (throwaway certificates from the local openssl, 127.0.0.1, no Docker, no building system, no vendor request):
every destination is refused by the runtime's empty destination policy, so no connection beyond loopback is ever attempted.
The isolated-Docker proof is a separate, manual run (see docs/BMS_CONNECTIONS.md); the Compose checks here are static (`docker compose config`).
"""
from __future__ import annotations

import asyncio
import json
import logging
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api import bms_connections_api as api
from connectors.runtime.builtin import default_registry
from connectors.runtime.connection_test import DestinationPolicy
from tests.fixtures.service_support import TOKEN, make_dirs, make_service, make_tls_material

ROOT = Path(__file__).resolve().parents[2]
PASSWORD = "Sup3r-Secret-Pw!"
PREPARED = {"adapter_id": "anzma.ebo-ews", "settings": {"base_url": "https://ebo.site.test", "user": "svc"}, "secrets": {"password": PASSWORD}}


@pytest.fixture(scope="module")
def tls(tmp_path_factory):
    return make_tls_material(tmp_path_factory.mktemp("core-op-tls"))


@pytest.fixture
def runtime(tmp_path, tls):
    service = make_service(make_dirs(tmp_path), default_registry(), tls_cert_file=tls["server.pem"], tls_key_file=tls["server.key"],
                           connection_policy=DestinationPolicy())            # empty allow-list: every destination refused
    service.start()
    yield service
    service.shutdown()


def settings(runtime, tls, **over):
    base = dict(runtime_url=f"https://localhost:{runtime.operator_port}", runtime_token=TOKEN, runtime_ca_file=tls["ca.pem"], runtime_timeout_seconds=10)
    return SimpleNamespace(**{**base, **over})


def ask(runtime, tls, **over):
    return asyncio.run(api._ask_runtime(settings(runtime, tls, **over), PREPARED))


def refused(runtime, tls, **over):
    with pytest.raises(HTTPException) as err:
        ask(runtime, tls, **over)
    assert err.value.status_code == 503
    return err.value.detail


def test_core_reaches_the_runtime_over_verified_tls_and_gets_a_classified_result(runtime, tls):
    result = ask(runtime, tls)
    assert result["ok"] is False and result["category"] == "policy" and result["failed_stage"] == "destination"
    assert [s["id"] for s in result["stages"]][:2] == ["configuration", "destination"]
    assert PASSWORD not in json.dumps(result)                        # the credential is never echoed back


def test_a_certificate_from_an_untrusted_ca_is_rejected(runtime, tls):
    detail = refused(runtime, tls, runtime_ca_file=tls["other-ca.pem"])
    assert detail["code"] == "RUNTIME_UNAVAILABLE" and "certificate" not in detail["message"].lower()


def test_without_a_ca_file_the_private_ca_is_not_trusted(runtime, tls):
    assert refused(runtime, tls, runtime_ca_file="")["code"] == "RUNTIME_UNAVAILABLE"        # system roots do not know the private CA


def test_a_certificate_for_another_name_is_rejected(runtime, tls):
    # the certificate names localhost and 127.0.0.1 only: any other name that reaches the same listener must fail host-name verification
    assert refused(runtime, tls, runtime_url=f"https://localhost.localdomain:{runtime.operator_port}")["code"] == "RUNTIME_UNAVAILABLE"


def test_a_missing_ca_file_fails_safely(runtime, tls, tmp_path):
    assert refused(runtime, tls, runtime_ca_file=str(tmp_path / "absent.pem"))["code"] == "RUNTIME_UNAVAILABLE"


def test_plain_http_to_the_tls_listener_gets_no_usable_answer(runtime, tls):
    assert refused(runtime, tls, runtime_url=f"http://localhost:{runtime.operator_port}")["code"] == "RUNTIME_UNAVAILABLE"


def test_a_wrong_token_is_reported_as_a_credential_problem_without_the_token(runtime, tls, caplog):
    with caplog.at_level(logging.DEBUG):
        detail = refused(runtime, tls, runtime_token="w" * 40)
    assert detail["code"] == "RUNTIME_AUTH_FAILED" and "w" * 40 not in json.dumps(detail) and "w" * 40 not in caplog.text and TOKEN not in caplog.text


def test_repeated_wrong_tokens_hit_the_runtime_limiter_and_core_stays_generic(runtime, tls):
    codes = []
    for _ in range(7):
        codes.append(refused(runtime, tls, runtime_token="w" * 40)["code"])
    assert set(codes) == {"RUNTIME_AUTH_FAILED"}                       # 401 and the later 429 look the same to the browser
    # the runtime's per-address limiter now also refuses the CORRECT token for a while: Core reports it generically, never the limiter's text
    assert refused(runtime, tls)["code"] == "RUNTIME_AUTH_FAILED"


def test_a_stalled_runtime_times_out_instead_of_hanging(tmp_path, tls):
    import socket
    import ssl
    import threading
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    stop = threading.Event()
    def stall():
        server.settimeout(0.2)
        held = []
        while not stop.is_set():
            try:
                held.append(server.accept()[0])         # accept, never answer
            except OSError:
                pass
    thread = threading.Thread(target=stall, daemon=True)
    thread.start()
    try:
        s = SimpleNamespace(runtime_url=f"https://localhost:{server.getsockname()[1]}", runtime_token=TOKEN, runtime_ca_file=tls["ca.pem"], runtime_timeout_seconds=1)
        with pytest.raises(HTTPException) as err:
            asyncio.run(api._ask_runtime(s, PREPARED))
        assert err.value.detail["code"] == "RUNTIME_UNAVAILABLE"
    finally:
        stop.set()
        server.close()
    _ = ssl


def test_the_runtime_audits_the_candidate_test_without_secrets_or_the_token(runtime, tls, caplog):
    with caplog.at_level(logging.INFO, logger="anzma.connectors.audit"):
        ask(runtime, tls)
    lines = [r.getMessage() for r in caplog.records if r.name == "anzma.connectors.audit"]
    assert any("connection-test-candidate" in line for line in lines)
    assert all(PASSWORD not in line and TOKEN not in line and "ebo.site.test" not in line for line in lines)


def test_missing_or_short_core_settings_mean_not_configured(monkeypatch):
    from app.boxes.config.api import config_box
    monkeypatch.setenv("ANZMA_RUNTIME_OPERATOR_URL", "https://connector-runtime:18113")
    monkeypatch.setenv("ANZMA_RUNTIME_OPERATOR_TOKEN", "short")
    assert config_box().connectors().runtime_token == ""
    monkeypatch.setenv("ANZMA_RUNTIME_OPERATOR_TOKEN", TOKEN)
    monkeypatch.setenv("ANZMA_RUNTIME_OPERATOR_URL", "http://connector-runtime:18113")            # plain http to a non-loopback name
    assert config_box().connectors().runtime_url == ""
    monkeypatch.setenv("ANZMA_RUNTIME_OPERATOR_URL", "https://connector-runtime:18113")
    cfg = config_box().connectors()
    assert cfg.runtime_url == "https://connector-runtime:18113" and TOKEN not in repr(cfg)


def test_the_runtime_refuses_a_network_bind_without_tls():
    from connectors.runtime.operator_api import prepare_transport
    assert prepare_transport("127.0.0.1")[0] == "http-loopback"        # the loopback default still works (backward compatible)
    with pytest.raises(ValueError):
        prepare_transport("0.0.0.0")                                   # ... but a network bind needs TLS
    with pytest.raises(ValueError):
        prepare_transport("0.0.0.0", "/missing/server.pem", "/missing/server.key")


# ------------------------------------------------------------------------------------------------------------- Compose (static)
@pytest.fixture(scope="module")
def compose():
    if not shutil.which("docker"):
        pytest.skip("docker CLI not available")
    out = subprocess.run(["docker", "compose", "-f", str(ROOT / "deploy/compose/docker-compose.yml"), "--profile", "runtime", "config", "--format", "json"],
                         env={"PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin", "PGPASSWORD": "x", "ANZMA_API_TOKEN": "x" * 24, "HOME": str(Path.home())},
                         capture_output=True, text=True)
    if out.returncode != 0:
        pytest.skip("docker compose config unavailable: " + out.stderr[:200])
    return json.loads(out.stdout)


def test_compose_publishes_no_operator_port_and_uses_a_private_internal_network(compose):
    rt = compose["services"]["connector-runtime"]
    assert not rt.get("ports")                                         # nothing published to the host
    assert [str(p["target"]) if isinstance(p, dict) else str(p) for p in rt["expose"]] == ["18113"]
    assert set(rt["networks"]) == {"default", "operator"} and set(compose["services"]["api"]["networks"]) == {"default", "operator"}
    assert compose["networks"]["operator"]["internal"] is True
    for name, service in compose["services"].items():
        if name not in ("api", "connector-runtime"):
            assert "operator" not in (service.get("networks") or {}), name          # nothing else joins the operator network


def test_compose_defaults_keep_the_operator_loopback_only_and_fail_closed(compose):
    env = compose["services"]["connector-runtime"]["environment"]
    assert env["ANZMA_RUNTIME_BIND"] == "127.0.0.1" and env["ANZMA_OPERATOR_TLS_CERT_FILE"] == "" and env["ANZMA_OPERATOR_TLS_KEY_FILE"] == ""
    assert "ANZMA_OPERATOR_INSECURE_HTTP" not in env                   # the development-only flag is never wired
    core = compose["services"]["api"]["environment"]
    assert core["ANZMA_RUNTIME_OPERATOR_URL"] == "" and core["ANZMA_RUNTIME_OPERATOR_TOKEN"] == ""


def test_compose_mounts_the_key_only_into_the_runtime_and_only_the_ca_into_core(compose):
    targets = lambda name: {v["target"]: v for v in compose["services"][name]["volumes"]}      # noqa: E731
    assert targets("connector-runtime")["/etc/anzma-runtime/operator-tls"]["read_only"] is True
    assert targets("api")["/etc/anzma/operator-ca"]["read_only"] is True
    assert targets("api")["/etc/anzma/operator-ca"]["source"] != targets("connector-runtime")["/etc/anzma-runtime/operator-tls"]["source"]


def test_certificate_script_makes_a_ca_and_a_server_certificate_for_the_service_name(tmp_path):
    if not shutil.which("openssl"):
        pytest.skip("openssl not available")
    run = lambda *a: subprocess.run(["bash", str(ROOT / "scripts/make_operator_tls.sh"), *a], capture_output=True, text=True)      # noqa: E731
    first = run(str(tmp_path))
    assert first.returncode == 0, first.stderr
    assert (tmp_path / "core/ca.pem").exists() and (tmp_path / "runtime/server.key").exists() and not (tmp_path / "core/ca.key").exists()
    assert run(str(tmp_path)).returncode != 0                          # never overwrites
    text = subprocess.run(["openssl", "x509", "-in", str(tmp_path / "runtime/server.pem"), "-noout", "-ext", "subjectAltName,extendedKeyUsage"],
                          capture_output=True, text=True).stdout
    assert "DNS:connector-runtime" in text and "TLS Web Server Authentication" in text
    verify = subprocess.run(["openssl", "verify", "-CAfile", str(tmp_path / "core/ca.pem"), str(tmp_path / "runtime/server.pem")], capture_output=True, text=True)
    assert verify.returncode == 0
    (tmp_path / "runtime/server.key").unlink()
    (tmp_path / "runtime/server.pem").unlink()
    assert run(str(tmp_path), "--server-only").returncode == 0           # renewal re-issues from the existing CA, CA unchanged
