"""Static checks of the connector-runtime deployment for the EBO adapter: CA mount, host mapping, and the instance-file `ca_file` setting.
Offline: parses files only; no Docker, no network."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")
ROOT = Path(__file__).resolve().parents[2]
COMPOSE = yaml.safe_load((ROOT / "deploy/compose/docker-compose.yml").read_text())
SERVICE = COMPOSE["services"]["connector-runtime"]
CA_PATH = "/etc/anzma-runtime/ca/ebo-demo-root-ca.pem"


def test_ca_directory_is_mounted_read_only_at_the_container_path():
    mounts = [v for v in SERVICE["volumes"] if v.endswith("/etc/anzma-runtime/ca:ro")]
    assert len(mounts) == 1 and "ANZMA_RUNTIME_CA_HOST_DIR:-runtime_ca" in mounts[0]
    assert "runtime_ca" in COMPOSE["volumes"]
    assert "/etc/anzma-runtime/ca" in (ROOT / "connectors/runtime/Dockerfile").read_text()


def test_the_ebo_host_is_mapped_inside_the_container_and_overridable():
    assert SERVICE["extra_hosts"] == ["${ANZMA_RUNTIME_EBO_HOST:-DESKTOP-2J0L3QF:192.168.1.24}"]
    assert "ANZMA_RUNTIME_EBO_HOST=" in (ROOT / "deploy/examples/.env.example").read_text()


def test_no_tls_verification_switch_is_set_in_the_runtime_service():
    assert "VERIFY_TLS" not in json.dumps(SERVICE).upper()


def test_the_ebo_instance_file_with_ca_file_is_accepted_by_the_runtime_loader():
    from connectors.runtime.builtin import default_registry
    from connectors.runtime.instance_files import FORMAT, parse_instance_file
    doc = {"format": FORMAT, "instance_id": "ebo-lab", "adapter_id": "anzma.ebo-ews",
           "settings": {"base_url": "https://DESKTOP-2J0L3QF", "user": "reader", "ca_file": CA_PATH},
           "secret_refs": {"password": "ebo-lab-password"}}
    cfg = parse_instance_file(json.dumps(doc).encode(), "ebo-lab", default_registry())
    assert cfg.settings["ca_file"] == CA_PATH and "verify_tls" not in cfg.settings
    bad = {**doc, "settings": {**doc["settings"], "verify_tls": False}}
    with pytest.raises(Exception):
        parse_instance_file(json.dumps(bad).encode(), "ebo-lab", default_registry())
