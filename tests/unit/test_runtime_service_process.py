"""P7-1 end to end, offline: the real ``python -m connectors.runtime`` process -> MQTT simulator (loopback) -> runtime -> fake Core (loopback).

Evidence level: SIMULATOR/OFFLINE. The process is real; the broker and Core are test doubles on 127.0.0.1. No Docker, no real system.
"""
import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from connectors.mqtt.simulator import MqttSimulator
from connectors.runtime.state_store import StateStore
from tests.fixtures.service_support import TOKEN, call, instance_doc, make_dirs, wait_for, write_instance, write_secret
from tests.unit.test_mqtt_runtime_flow import AHU, PW_A, RETAINED, mapping_doc
from tests.unit.test_runtime_integration_offline import CORE_KEY, FakeCore, serve

REPO = Path(__file__).resolve().parents[2]


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class Proc:
    def __init__(self, env):
        self.p = subprocess.Popen([sys.executable, "-m", "connectors.runtime"], cwd=REPO, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

    def wait(self, timeout=30):
        """For a process that is expected to exit by itself (a refused start)."""
        out = self.p.communicate(timeout=timeout)[0].decode()
        return self.p.returncode, out

    def stop(self, sig=signal.SIGTERM, timeout=20):
        if self.p.poll() is None:
            self.p.send_signal(sig)
        out = self.p.communicate(timeout=timeout)[0].decode()
        return self.p.returncode, out


@pytest.fixture
def world(tmp_path):
    FakeCore.batches, FakeCore.mode, FakeCore.auth = [], "ok", []
    dirs = make_dirs(tmp_path)
    write_secret(dirs["secrets"], "core_api_key", CORE_KEY)
    write_secret(dirs["secrets"], "operator_token", TOKEN)
    write_secret(dirs["secrets"], "mq-pass", PW_A)
    sim = MqttSimulator(retained=dict(RETAINED), password=PW_A).start()
    core, core_url = serve(FakeCore)
    mapping = os.path.join(dirs["config"], "mapping.json")
    json.dump(mapping_doc("mq-ahu", AHU), open(mapping, "w"))
    write_instance(dirs["config"], "mq-ahu", instance_doc(
        "mq-ahu", "anzma.mqtt", {"broker": sim.address, "username": "anzma", "tls": False, "allow_cleartext": True, "listen_seconds": 1.0,
                                 "timeout_seconds": 1.0, "mapping_path": mapping}, {"password": "mq-pass"}, interval_seconds=1))
    port = free_port()
    env = {"PATH": os.environ.get("PATH", ""), "PYTHONDONTWRITEBYTECODE": "1", "ANZMA_RUNTIME_CONFIG_DIR": dirs["config"],
           "ANZMA_RUNTIME_STATE_DIR": dirs["state"], "ANZMA_SECRETS_DIR": dirs["secrets"], "ANZMA_CORE_URL": core_url,
           "ANZMA_RUNTIME_PORT": str(port), "ANZMA_RUNTIME_SHUTDOWN_SECONDS": "10"}
    yield dirs, env, port
    sim.stop()
    core.shutdown()
    core.server_close()


def operator(port, path, method="GET", body=None):
    class S:
        operator_port = port
    return call(S, method, path, body=body)


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes, symlinks or locking (Linux only)")
def test_the_service_process_delivers_telemetry_serves_the_operator_surface_and_stops_cleanly_on_sigterm(world):
    dirs, env, port = world
    proc = Proc(env)
    try:
        wait_for(lambda: FakeCore.batches, timeout=40)
        assert set(FakeCore.auth) == {"Bearer " + CORE_KEY}                          # the Core key came from the mounted secret file
        status, body, _ = wait_for(lambda: (lambda r: r if r[0] == 200 and r[1]["instances"] and r[1]["instances"][0]["runs"] >= 1 else None)(
            operator(port, "/v1/instances")), timeout=20)
        assert body["service"]["phase"] == "running" and body["instances"][0]["state"] == "RUNNING" and body["instances"][0]["mode"] == "sync"
        assert operator(port, "/v1/instances/mq-ahu", "GET")[0] == 200
    finally:
        code, output = proc.stop()
    assert code == 0, output
    for secret in (PW_A, CORE_KEY, TOKEN):
        assert secret not in output
    assert "shutdown requested" in output
    saved = json.load(open(os.path.join(dirs["state"], "state.json")))["instances"]["mq-ahu"]
    assert saved["circuit_open"] is False and saved["last_success_at"] and set(saved) == {
        "config_digest", "circuit_open", "consecutive_failures", "last_success_at", "last_error_category"}
    store = StateStore(dirs["state"])
    store.acquire()                      # the lock was released by the stopped process
    store.release()


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes, symlinks or locking (Linux only)")
def test_a_second_process_on_the_same_state_directory_is_refused_while_the_first_keeps_running(world):
    dirs, env, port = world
    first = Proc(env)
    try:
        wait_for(lambda: FakeCore.batches, timeout=40)
        second = Proc({**env, "ANZMA_RUNTIME_PORT": str(free_port())})
        code, output = second.wait()
        assert code == 2 and "another runtime already holds this state directory" in output
        assert operator(port, "/v1/instances")[0] == 200                              # the first is unaffected
    finally:
        assert first.stop()[0] == 0


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes, symlinks or locking (Linux only)")
def test_a_restart_keeps_the_saved_state_and_resumes_delivery(world):
    dirs, env, port = world
    first = Proc(env)
    wait_for(lambda: FakeCore.batches, timeout=40)
    assert first.stop()[0] == 0
    delivered = len(FakeCore.batches)
    second = Proc(env)
    try:
        wait_for(lambda: len(FakeCore.batches) > delivered, timeout=40)
    finally:
        assert second.stop()[0] == 0


@pytest.mark.parametrize("drop", ["ANZMA_RUNTIME_CONFIG_DIR", "ANZMA_CORE_URL", "ANZMA_SECRETS_DIR"])
def test_missing_service_settings_exit_2_without_starting(world, drop):
    dirs, env, port = world
    code, output = Proc({k: v for k, v in env.items() if k != drop}).wait()
    assert code == 2 and drop in output and "Traceback" not in output


def test_missing_operator_token_exits_2_and_names_no_value(world):
    dirs, env, port = world
    os.chmod(os.path.join(dirs["secrets"], "operator_token"), 0o600)
    os.unlink(os.path.join(dirs["secrets"], "operator_token"))
    code, output = Proc(env).wait()
    assert code == 2 and "operator token" in output and PW_A not in output and "Traceback" not in output
