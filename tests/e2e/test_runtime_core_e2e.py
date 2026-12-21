"""Connector runtime -> REAL Core API -> REAL PostgreSQL, end to end, in a disposable Compose project.

NOT a mock: the runtime container (connectors/runtime/Dockerfile) runs the Reference REST adapter against the vendor simulator (a real HTTP
server with bearer auth on the runtime container's loopback) and delivers through ``HttpCoreSink`` to the real Core API container, which
authenticates the per-source key, validates and writes to PostgreSQL. Assertions read the database (psql in the db container), the
runtime's operator status and its logs.

Opt-in (needs Docker, builds two images, ~5 minutes):   ANZMA_RT_E2E=1 python -m pytest tests/e2e/test_runtime_core_e2e.py -q -s
Run it from the repository root. The project name is generated (`anzma-rt-e2e-<random>`) and is torn down with `down -v`; no other Compose project,
no development database and no host port other than one random 127.0.0.1 port for Core is touched. All secrets are generated per run.

Scenario (one runtime, three instances, three different Core sources, one per-instance key each):
  good      mapped source: its 11 fixture events must land exactly once
  unmapped  valid key but no asset mappings: Core must reject every record and the instance must fail loudly (never "succeed")
  badkey    a key Core does not know: Core answers 401 and the instance must open its circuit with an AUTHENTICATION error
Order: Core is STOPPED first, so the first deliveries fail (retry, record CONNECTION failures, keep the batch in the adapter's outbox);
Core is then started and the runtime recovers by itself, with no duplicate rows.
"""
from __future__ import annotations

import json
import os
import secrets
import shutil
import subprocess
import time
import unittest
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = ["-f", str(ROOT / "deploy/compose/docker-compose.yml"), "-f", str(ROOT / "deploy/compose/docker-compose.demo-seed.yml"),
           "-f", str(ROOT / "deploy/compose/docker-compose.runtime-e2e.yml")]   # the e2e maps seeded assets (MAIN-TOWER)
PROJECT = "anzma-rt-e2e-" + secrets.token_hex(4)
BUILDING = "MAIN-TOWER"
MAPPINGS = ["door-north-01=ACS-RDR-01", "door-south-01=ACS-RDR-02", "ahu-03=HVAC-AHU-01", "camera-02=CCTV-CAM-01", "switch-02=NET-SW-01"]
FIXTURE = json.loads((ROOT / "connectors/reference_rest/fixture/events.json").read_text(encoding="utf-8"))
FIXTURE_IDS = {e["id"] for e in FIXTURE}
SECRETS_DIR, CONFIG_DIR, STATE_DIR = "/run/anzma-secrets", "/etc/anzma-runtime/instances", "/var/lib/anzma-runtime/state"
RUN_SECRETS = {"PGPASSWORD": secrets.token_hex(16), "ANZMA_API_TOKEN": secrets.token_hex(16), "E2E_UPSTREAM_TOKEN": "up-" + secrets.token_hex(16)}
BAD_KEY = "azk_" + "0" * 12 + "_" + secrets.token_urlsafe(32)
OPERATOR_TOKEN = "op-" + secrets.token_hex(24)

ENABLED = os.getenv("ANZMA_RT_E2E") == "1" and shutil.which("docker") is not None
pytestmark = pytest.mark.skipif(not ENABLED, reason="set ANZMA_RT_E2E=1 (needs Docker): builds and runs a disposable Core + PostgreSQL + runtime stack")


def dc(*args: str, check: bool = True, input: str | None = None, timeout: int = 900) -> subprocess.CompletedProcess:
    env = {**os.environ, **RUN_SECRETS, "COMPOSE_PROFILES": "runtime,runtime-e2e", "MSYS_NO_PATHCONV": "1"}
    for name in ("ANZMA_CORE_URL", "ANZMA_RUNTIME_CONFIG_HOST_DIR", "ANZMA_RUNTIME_STATE_HOST_DIR", "ANZMA_RUNTIME_SECRETS_HOST_DIR", "ANZMA_CORE_ALLOW_HTTP_HOSTS"):
        env.pop(name, None)       # a developer shell must not redirect the disposable stack
    done = subprocess.run(["docker", "compose", "-p", PROJECT, *COMPOSE, *args], cwd=ROOT, env=env, input=input, text=True,
                          capture_output=True, timeout=timeout)
    if check and done.returncode != 0:
        raise AssertionError(f"docker compose {' '.join(args)[:80]} failed ({done.returncode}):\n{done.stdout[-1500:]}\n{done.stderr[-2500:]}")
    return done


def sql(query: str) -> list[list[str]]:
    out = dc("exec", "-T", "db", "psql", "-U", "postgres", "-d", "anzma", "-At", "-F", "|", "-c", query).stdout
    return [line.split("|") for line in out.splitlines() if line]


def scalar(query: str) -> str:
    rows = sql(query)
    return rows[0][0] if rows else ""


def put_file(path: str, content: str, mode: str = "0400") -> None:
    dc("run", "--rm", "--no-deps", "-T", "--entrypoint", "sh", "provision", "-c",
       f"umask 077 && cat > {path} && chown 10001:10001 {path} && chmod {mode} {path}", input=content)


def provision(source: str, *, maps: bool) -> None:
    args = ["run", "--rm", "--no-deps", "-T", "provision", "scripts/provision_runtime_source.py", "--source-code", source,
            "--building-code", BUILDING, "--connector-name", "reference-rest", "--connector-version", "1.0",
            "--secrets-dir", SECRETS_DIR, "--key-ref", f"{source}-core-key", "--owner-uid", "10001"]
    if maps:
        for m in MAPPINGS:
            args += ["--map", m]
    out = dc(*args)
    assert "azk_" not in out.stdout + out.stderr, "provisioning must never print the key"


def instance_doc(instance: str, source: str, lookback: int) -> str:
    return json.dumps({"format": "anzma-instance/1", "instance_id": instance, "adapter_id": "anzma.reference-rest",
                       "settings": {"base_url": "http://127.0.0.1:18111", "source_code": source, "building_code": BUILDING,
                                    "state_path": f"{STATE_DIR}/{instance}.sqlite3", "lookback_seconds": lookback},
                       "secret_refs": {"token": "upstream-token"}, "core_key_ref": f"{source}-core-key",
                       "interval_seconds": 10, "max_consecutive_failures": 30})


def operator_status() -> dict:
    code = ("import json,urllib.request;t=open('/run/anzma-secrets/operator_token').read().strip();"
            "r=urllib.request.Request('http://127.0.0.1:18113/v1/instances',headers={'Authorization':'Bearer '+t});"
            "print(urllib.request.urlopen(r,timeout=5).read().decode())")
    return json.loads(dc("exec", "-T", "connector-runtime", "python", "-c", code).stdout)


def instance(name: str) -> dict:
    return next(i for i in operator_status()["instances"] if i["instance_id"] == name)


def wait_for(predicate, what: str, seconds: int = 120, every: float = 2.0):
    deadline, last = time.monotonic() + seconds, None
    while time.monotonic() < deadline:
        try:
            last = predicate()
            if last:
                return last
        except (AssertionError, KeyError, StopIteration, json.JSONDecodeError, ValueError):
            pass
        time.sleep(every)
    raise AssertionError(f"timed out after {seconds}s waiting for: {what} (last: {last})")


def source_rows(source: str, table: str) -> int:
    return int(scalar(f"SELECT count(*) FROM {table} t JOIN data_sources s USING (source_id) WHERE s.source_code='{source}'"))


@unittest.skipUnless(ENABLED, "set ANZMA_RT_E2E=1")
class RuntimeToCoreEndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        assert PROJECT.startswith("anzma-rt-e2e-")
        cls.sources = {"good": f"rt-e2e-good-{secrets.token_hex(2)}", "unmapped": f"rt-e2e-unmapped-{secrets.token_hex(2)}",
                       "badkey": f"rt-e2e-badkey-{secrets.token_hex(2)}"}
        try:
            dc("build", "api", "connector-runtime", "provision")
            dc("up", "-d", "--wait", "--no-deps", "db")
            dc("run", "--rm", "--no-deps", "migrate")
            dc("up", "-d", "--wait", "--no-deps", "api")
            provision(cls.sources["good"], maps=True)
            provision(cls.sources["unmapped"], maps=False)
            for name in ("good", "unmapped"):    # the fixture is dated November 2026: lift the 90-day back-date default for these disposable sources only
                sql(f"UPDATE data_sources SET max_backdate_days=36500 WHERE source_code='{cls.sources[name]}'")
            put_file(f"{SECRETS_DIR}/{cls.sources['badkey']}-core-key", BAD_KEY)
            put_file(f"{SECRETS_DIR}/upstream-token", RUN_SECRETS["E2E_UPSTREAM_TOKEN"])
            put_file(f"{SECRETS_DIR}/operator_token", OPERATOR_TOKEN)
            lookback = int((datetime.now(timezone.utc) - datetime(2026, 10, 31, tzinfo=timezone.utc)).total_seconds())
            for inst, name in (("ref-good", "good"), ("ref-unmapped", "unmapped"), ("ref-badkey", "badkey")):
                put_file(f"{CONFIG_DIR}/{inst}.json", instance_doc(inst, cls.sources[name], lookback), "0444")
            # Core is DOWN while the runtime starts: the first deliveries must fail, retry and be kept, not lost.
            dc("stop", "api")
            dc("up", "-d", "--no-deps", "connector-runtime")
        except BaseException:
            cls.tearDownClass()
            raise

    @classmethod
    def tearDownClass(cls):
        done = dc("down", "-v", "--remove-orphans", check=False)
        left = subprocess.run(["docker", "ps", "-a", "--filter", f"name={PROJECT}", "--format", "{{.Names}}"], capture_output=True, text=True).stdout
        print(f"\n[teardown] down -v rc={done.returncode}; leftover containers: {left.strip() or 'none'}")

    # -------------------------------------------------------------------------------------------- tests run in name order (t1, t2, ...)
    def test_t1_the_runtime_starts_and_a_core_outage_is_survived_without_losing_or_inventing_data(self):
        snapshot = wait_for(lambda: operator_status() if operator_status()["service"]["phase"] == "running" else None, "runtime phase running", 90)
        self.assertEqual(snapshot["service"]["config_errors"], [])
        good = wait_for(lambda: (i := instance("ref-good"))["consecutive_failures"] >= 1 and i, "ref-good records a delivery failure while Core is down", 90)
        self.assertEqual(good["state"], "RUNNING")                               # retryable: still scheduled, circuit closed
        self.assertEqual(good["last_error"]["category"], "CONNECTION")
        self.assertEqual(source_rows(self.sources["good"], "event_records"), 0)  # nothing reached the database

    def test_t2_core_comes_back_and_the_runtime_recovers_by_itself(self):
        dc("up", "-d", "--no-deps", "--wait", "api")    # (`start` refuses: the one-shot migrate container no longer exists)
        wait_for(lambda: dc("exec", "-T", "api", "python", "-c", "import urllib.request;urllib.request.urlopen('http://localhost:8000/ready',timeout=3)",
                            check=False).returncode == 0, "Core ready again", 90)
        wait_for(lambda: source_rows(self.sources["good"], "event_records") == len(FIXTURE), "all fixture events persisted", 150)
        good = wait_for(lambda: (i := instance("ref-good"))["consecutive_failures"] == 0 and i["last_success_at"] and i, "ref-good healthy again", 60)
        self.assertEqual(good["state"], "RUNNING")

    def test_t3_the_records_are_in_postgresql_exactly_once_and_belong_to_the_right_source(self):
        sid = self.sources["good"]
        rows = sql(f"SELECT e.source_event_id, a.asset_code FROM event_records e JOIN data_sources s USING (source_id) "
                   f"JOIN assets a ON a.asset_id=e.asset_id WHERE s.source_code='{sid}' ORDER BY 1")
        self.assertEqual({r[0] for r in rows}, FIXTURE_IDS)
        self.assertEqual(len(rows), len(FIXTURE), "one row per source event, no duplicates despite the failed attempts and retries")
        self.assertGreaterEqual(int(scalar(f"SELECT count(*) FROM ingestion_batches b JOIN data_sources s USING (source_id) WHERE s.source_code='{sid}'")), 1)
        self.assertEqual(scalar(f"SELECT sum(accepted_count) FROM ingestion_batches b JOIN data_sources s USING (source_id) WHERE s.source_code='{sid}'"),
                         str(len(FIXTURE)))
        for other in ("unmapped", "badkey"):
            self.assertEqual(source_rows(self.sources[other], "event_records"), 0)

    def test_t4_replaying_a_batch_through_the_real_api_creates_no_duplicates(self):
        from connectors.engine.batch import CONTRACT_VERSION
        from connectors.reference_rest.connector import canonical_batch
        from connectors.runtime import HttpCoreSink
        sid = self.sources["good"]
        key = dc("run", "--rm", "--no-deps", "-T", "--entrypoint", "cat", "provision", f"{SECRETS_DIR}/{sid}-core-key").stdout.strip()
        core = "http://" + dc("port", "api", "8000").stdout.strip().replace("0.0.0.0", "127.0.0.1")   # queried now: the random host port changes when Core restarts
        sink = HttpCoreSink(core, key, allow_http_hosts=["127.0.0.1"])
        batch = canonical_batch(list(FIXTURE), sid, BUILDING)
        self.assertEqual(batch["contract_version"], CONTRACT_VERSION)
        first = sink.submit(batch)         # a NEW batch_id carrying the same source events: event-level duplicates
        self.assertEqual(first["counts"]["accepted"], 0)
        self.assertEqual(first["counts"]["duplicate"], len(FIXTURE))
        second = sink.submit(batch)        # the SAME batch_id again: batch-level idempotent replay, answer identical
        self.assertEqual(second["batch_id"], first["batch_id"])
        self.assertEqual(second["counts"], first["counts"])
        self.assertEqual(source_rows(sid, "event_records"), len(FIXTURE))

    def test_t5_an_unmapped_source_is_rejected_by_core_and_fails_loudly(self):
        unmapped = wait_for(lambda: (i := instance("ref-unmapped"))["state"] == "FAILED" and i, "ref-unmapped opens its circuit", 90)
        self.assertEqual(unmapped["last_error"]["category"], "CORE_REJECTED")
        sid = self.sources["unmapped"]
        self.assertEqual(source_rows(sid, "event_records"), 0)
        reasons = {r[0] for r in sql(f"SELECT DISTINCT r.reason_code FROM ingestion_rejections r JOIN ingestion_batches b USING (ingestion_batch_id) "
                                     f"JOIN data_sources s ON s.source_id=b.source_id WHERE s.source_code='{sid}'")}
        self.assertEqual(reasons, {"ASSET_UNRESOLVED"})

    def test_t6_a_key_core_does_not_know_is_refused_and_opens_the_circuit(self):
        badkey = wait_for(lambda: (i := instance("ref-badkey"))["state"] == "FAILED" and i, "ref-badkey opens its circuit", 90)
        self.assertEqual(badkey["last_error"]["category"], "AUTHENTICATION")
        self.assertEqual(source_rows(self.sources["badkey"], "event_records"), 0)
        self.assertEqual(instance("ref-good")["state"], "RUNNING")       # one instance failing never changes another

    def test_t7_a_runtime_restart_keeps_open_circuits_and_never_duplicates(self):
        sid = self.sources["good"]
        dc("restart", "connector-runtime")
        wait_for(lambda: operator_status()["service"]["phase"] == "running", "runtime running after restart", 90)
        time.sleep(25)                                                    # at least two scheduled runs
        self.assertEqual(instance("ref-badkey")["state"], "FAILED")       # saved circuit restored, no new attempt with the bad key
        self.assertEqual(instance("ref-unmapped")["state"], "FAILED")
        self.assertEqual(instance("ref-good")["state"], "RUNNING")
        self.assertEqual(source_rows(sid, "event_records"), len(FIXTURE))

    def test_t8_no_secret_appears_in_the_runtime_or_core_logs(self):
        logs = dc("logs", "--no-color", "connector-runtime", "api").stdout
        keys = [dc("run", "--rm", "--no-deps", "-T", "--entrypoint", "cat", "provision", f"{SECRETS_DIR}/{self.sources[n]}-core-key").stdout.strip()
                for n in ("good", "unmapped")]
        for secret in (*keys, BAD_KEY, RUN_SECRETS["E2E_UPSTREAM_TOKEN"], OPERATOR_TOKEN):
            self.assertNotIn(secret, logs)
        self.assertIn("runtime running", logs)                           # the logs were really read


if __name__ == "__main__":
    unittest.main()
