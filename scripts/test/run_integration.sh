#!/usr/bin/env bash
# Integration suite in the isolated runner: disposable stack, tests inside the compose network (PGHOST=db).
# Usage (Git Bash or Linux, repo root):  scripts/test/run_integration.sh [logfile]
#   default logfile: .test-logs/integration-run.log (git-ignored)
# Never touches any other compose project. Tears down with `down -v` and prints what is left (should be nothing).
#
# EXIT CODE: 0 = every run passed; 1 = at least one run failed; 2 = refused / setup failed (see scripts/test/in_container.sh);
#            other non-zero = docker/compose problem. The exit code of the tests container is propagated unchanged.
# Credentials and the guard token are generated fresh on EVERY run (anything in the caller's environment is ignored),
# are passed only through the process environment, and are never written to a file.
set -u
cd "$(dirname "$0")/../.."
PROJECT=${ANZMA_TEST_PROJECT:-anzma-boxes-it}   # a second disposable name lets two runs go in parallel
case "$PROJECT" in anzma-boxes-*) ;; *) echo "refusing: project must start with anzma-boxes-"; exit 2;; esac
mkdir -p .test-logs
LOG="${1:-.test-logs/integration-run.log}"
FILES=(-f deploy/compose/docker-compose.yml -f deploy/compose/docker-compose.test.yml)
# The suites and goldens expect the demo data. ANZMA_RUNNER_NO_SEED=1 builds the database without it (client-install check; the seed-based suites then fail by design).
[ "${ANZMA_RUNNER_NO_SEED:-}" = 1 ] || FILES+=(-f deploy/compose/docker-compose.demo-seed.yml)
if [ -e .env ]; then   # existence check only; the file is never read. An empty file hides it from the tests container.
  : > .test-logs/empty.env
  FILES+=(-f deploy/compose/docker-compose.test-mask-env.yml)
fi
[ -n "${ANZMA_RUNNER_EXTRA_COMPOSE:-}" ] && FILES+=(-f "$ANZMA_RUNNER_EXTRA_COMPOSE")   # optional extra override, e.g. a writable golden folder to record goldens on purpose
rand() { python -c "import secrets;print(secrets.token_hex(16))"; }
export PGUSER=postgres PGDATABASE=anzma PGPASSWORD="$(rand)" ANZMA_API_TOKEN="$(rand)" ANZMA_TEST_RUN_TOKEN="$(rand)"
unset ANZMA_AUTH_DISABLED ANZMA_ENVIRONMENT
export MSYS_NO_PATHCONV=1
# Not published (the override resets db ports); set anyway so no default port (5432/8000/11434) can be bound.
export DB_HOST_PORT=18432 API_HOST_PORT=18800 OLLAMA_HOST_PORT=18434
DONE=0
teardown() {
  [ "$DONE" = 1 ] && return; DONE=1
  { echo "### TEARDOWN: docker compose -p $PROJECT down -v --remove-orphans"
    docker compose -p "$PROJECT" "${FILES[@]}" down -v --remove-orphans 2>&1
    echo "### LEFTOVERS (each list must be empty below its header)"
    echo "--- docker ps -a --filter name=$PROJECT"; docker ps -a --filter "name=$PROJECT" --format '{{.Names}} {{.Status}}'
    echo "--- docker volume ls --filter name=$PROJECT"; docker volume ls --filter "name=$PROJECT" --format '{{.Name}}'
    echo "--- docker network ls --filter name=$PROJECT"; docker network ls --filter "name=$PROJECT" --format '{{.Name}}'
  } 2>&1 | tee -a "$LOG"
}
trap teardown EXIT
START=$(date +%s)
docker compose -p "$PROJECT" "${FILES[@]}" up -d --wait db 2>&1 | tee "$LOG"
[ "${PIPESTATUS[0]}" = 0 ] || exit 3
docker compose -p "$PROJECT" "${FILES[@]}" run --rm --no-deps tests 2>&1 | tee -a "$LOG"
RC=${PIPESTATUS[0]}
echo "### TESTS CONTAINER EXIT CODE: $RC   (elapsed $(( $(date +%s) - START ))s)" | tee -a "$LOG"
teardown
exit "$RC"
