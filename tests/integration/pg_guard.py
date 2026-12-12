"""R3-15 guard: DB integration tests run only against an explicitly named disposable PostgreSQL.

Rule: PGHOST and PGPORT must both be set in the environment (no defaults) and PGPORT
must be in 18000-19999. Anything else (unset, 5432, 8000, 25443, ...) is refused.

Single exception (in-container runner): PGHOST=db with PGPORT=5432 (the container-internal port on the
compose network, not a host port) is accepted ONLY when ALL of these hold:
  - the process is inside a container (/.dockerenv exists);
  - env ANZMA_TEST_RUNNER and env ANZMA_TEST_RUNNER_CONFIRM are both set, equal, and a random token
    (32+ lowercase hex characters). scripts/test/run_integration.sh generates a fresh token per run and
    docker-compose.test.yml passes it to the tests container under both names. No fixed string in this repo
    satisfies the check, so a hand-typed marker (e.g. ANZMA_TEST_RUNNER=anzma-boxes-it) is refused.
On a host (no /.dockerenv) none of this can be true, so the host rule is unchanged.
"""
from __future__ import annotations

import os
import re
from collections.abc import Mapping

PORT_MIN, PORT_MAX = 18000, 19999
RUNNER_MARKER_ENV = "ANZMA_TEST_RUNNER"
RUNNER_CONFIRM_ENV = "ANZMA_TEST_RUNNER_CONFIRM"
RUNNER_HOST, RUNNER_PORT = "db", 5432
_RUNNER_TOKEN = re.compile(r"[0-9a-f]{32,}")


def _in_isolated_runner(host: str, port: int, env: Mapping[str, str], *, in_container: bool | None = None) -> bool:
    if in_container is None:
        in_container = os.path.exists("/.dockerenv")
    marker = env.get(RUNNER_MARKER_ENV, "")
    return bool(in_container and host == RUNNER_HOST and port == RUNNER_PORT
                and _RUNNER_TOKEN.fullmatch(marker) and marker == env.get(RUNNER_CONFIRM_ENV))


def is_isolated_runner(env: Mapping[str, str] | None = None, *, in_container: bool | None = None) -> bool:
    """True only inside the isolated runner container (used by scripts/test/in_container.sh as well)."""
    env = os.environ if env is None else env
    try:
        port = int((env.get("PGPORT") or "").strip())
    except ValueError:
        return False
    return _in_isolated_runner((env.get("PGHOST") or "").strip(), port, env, in_container=in_container)


def disposable_pg_target(env: Mapping[str, str] | None = None, *, in_container: bool | None = None) -> tuple[str, int]:
    """Return (host, port) or raise RuntimeError explaining why the run is refused."""
    env = os.environ if env is None else env
    host = (env.get("PGHOST") or "").strip()
    raw_port = (env.get("PGPORT") or "").strip()
    if not host or not raw_port:
        raise RuntimeError(
            "Refusing DB integration tests: set PGHOST and PGPORT explicitly to a disposable "
            f"PostgreSQL on a host port in {PORT_MIN}-{PORT_MAX} (no defaults are used)."
        )
    try:
        port = int(raw_port)
    except ValueError:
        raise RuntimeError(f"Refusing DB integration tests: PGPORT={raw_port!r} is not an integer.") from None
    if _in_isolated_runner(host, port, env, in_container=in_container):
        return host, port
    if not PORT_MIN <= port <= PORT_MAX:
        raise RuntimeError(
            f"Refusing DB integration tests: PGPORT={port} is outside {PORT_MIN}-{PORT_MAX}."
        )
    return host, port


def require_disposable_pg() -> tuple[str, str]:
    """Same as disposable_pg_target but returns (host, port-as-str) for env-style use."""
    host, port = disposable_pg_target()
    return host, str(port)
