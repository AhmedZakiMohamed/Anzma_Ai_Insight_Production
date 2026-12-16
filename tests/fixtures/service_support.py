"""Helpers for the P7-1 runtime service tests: instance files, secret files, services built from stub adapters. Loopback only."""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request

from connectors.runtime import ConnectorRegistry
from connectors.runtime.instance_files import FORMAT
from connectors.runtime.secret_files import FileSecretStore
from connectors.runtime import state_store
from connectors.runtime.service import RuntimeService

TOKEN = "t" * 40
CORE_KEY = "core-key-secret-123456"
VENDOR_SECRET = "vendor-secret-value-98765"


def instance_doc(instance_id, adapter_id="stub.one", settings=None, secret_refs=None, **extra):
    return {"format": FORMAT, "instance_id": instance_id, "adapter_id": adapter_id,
            "settings": {"endpoint": "https://vendor.example/api"} if settings is None else settings,
            "secret_refs": {"key": "stub-key"} if secret_refs is None else secret_refs, **extra}


def write_instance(directory, instance_id, doc=None, name=None):
    path = os.path.join(directory, name or f"{instance_id}.json")
    with open(path, "w") as handle:
        json.dump(doc if doc is not None else instance_doc(instance_id), handle)
    return path


def write_secret(directory, reference, value, mode=0o400):
    path = os.path.join(directory, reference)
    if os.path.exists(path):
        os.chmod(path, 0o600)
    with open(path, "w") as handle:
        handle.write(value)
    os.chmod(path, mode)
    return path


def make_dirs(tmp_path):
    dirs = {n: str(tmp_path / n) for n in ("config", "state", "secrets")}
    for d in dirs.values():
        os.makedirs(d, exist_ok=True)
    write_secret(dirs["secrets"], "stub-key", VENDOR_SECRET)
    return dirs


def make_service(dirs, registry, *, sink=None, port=0, **kw):
    if state_store.fcntl is None:        # the runtime refuses to start without its POSIX single-writer lock (Linux only)
        import pytest
        pytest.skip("POSIX file locking (Linux only)")
    kw.setdefault("poll_seconds", 0.05)
    kw.setdefault("save_seconds", 0.05)
    return RuntimeService(dirs["config"], dirs["state"], registry, FileSecretStore(dirs["secrets"]), sink, operator_token=TOKEN,
                          bind="127.0.0.1", port=port, **kw)


def registry_of(*registrations):
    registry = ConnectorRegistry()
    for r in registrations:
        registry.register(r)
    return registry


def wait_for(predicate, timeout=8.0, step=0.02):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = predicate()
        if value:
            return value
        time.sleep(step)
    raise AssertionError("condition not met in time")


def call(service, method, path, *, token=TOKEN, body=None):
    """One HTTP call to the service's operator surface; returns (status, decoded JSON, raw text)."""
    request = urllib.request.Request(f"http://127.0.0.1:{service.operator_port}{path}", method=method, data=body,
                                     headers={"Authorization": f"Bearer {token}"} if token is not None else {})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            raw = response.read().decode()
            return response.status, json.loads(raw), raw
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode()
        return exc.code, json.loads(raw), raw


# ------------------------------------------------------------------------------------------------ throwaway TLS material (openssl)
def make_tls_material(directory):
    """A throwaway CA, a server certificate for 127.0.0.1/localhost, client certificates from that CA and from an unrelated CA. Loopback tests only."""
    import shutil
    import subprocess
    import pytest
    if not shutil.which("openssl"):
        pytest.skip("openssl binary not available")
    d = str(directory)

    def run(*args):
        subprocess.run(["openssl", *args], check=True, capture_output=True, cwd=d)

    def ca(name):
        run("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", f"{name}.key", "-out", f"{name}.pem", "-days", "2",
            "-subj", f"/CN={name}", "-addext", "basicConstraints=critical,CA:TRUE", "-addext", "keyUsage=critical,keyCertSign,cRLSign")

    def leaf(name, ca_name, cn, san, usage):
        with open(os.path.join(d, f"{name}.ext"), "w") as handle:
            handle.write(f"subjectAltName={san}\nextendedKeyUsage={usage}\nbasicConstraints=CA:FALSE\n")
        run("req", "-newkey", "rsa:2048", "-nodes", "-keyout", f"{name}.key", "-out", f"{name}.csr", "-subj", f"/CN={cn}")
        run("x509", "-req", "-in", f"{name}.csr", "-CA", f"{ca_name}.pem", "-CAkey", f"{ca_name}.key", "-CAcreateserial", "-out", f"{name}.pem",
            "-days", "2", "-extfile", f"{name}.ext")
    ca("ca")
    ca("other-ca")
    leaf("server", "ca", "localhost", "IP:127.0.0.1,DNS:localhost", "serverAuth")
    leaf("client", "ca", "operator-client", "DNS:operator-client", "clientAuth")
    leaf("stranger", "other-ca", "stranger", "DNS:stranger", "clientAuth")
    return {n: os.path.join(d, n) for n in ("ca.pem", "server.pem", "server.key", "client.pem", "client.key", "stranger.pem", "stranger.key", "other-ca.pem")}


def call_tls(port, method, path, *, token=TOKEN, cafile=None, client=None, body=None, server_hostname="localhost", max_version=None):
    """One HTTPS call to the operator surface; returns (status, decoded JSON). Raises ssl/OS errors when the handshake fails."""
    import http.client
    import ssl
    context = ssl.create_default_context(cafile=cafile)
    if client:
        context.load_cert_chain(*client)
    if max_version is not None:
        context.maximum_version = max_version
    connection = http.client.HTTPSConnection(server_hostname, port, context=context, timeout=10)
    try:
        headers = {"Authorization": f"Bearer {token}"} if token is not None else {}
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        raw = response.read().decode()
        return response.status, json.loads(raw) if raw else None
    finally:
        connection.close()
