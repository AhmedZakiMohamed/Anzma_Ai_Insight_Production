#!/usr/bin/env bash
# Runs INSIDE the tests container of the disposable stack (PGHOST=db). Not for host use.
#
# EXIT CODE (propagated by run_integration.sh):
#   0  every run passed (skipped tests are reported, not failures)
#   1  at least one run failed (pytest failures/errors/no tests collected, a script check failed, a group timed out)
#   2  refused to start or setup failed (guard, AUTH_DISABLED, pip, migrations, database creation)
set -u
cd /app

# --- guard: same rule as tests/integration/pg_guard.py (single owner of the rule) ---
PYTHONPATH=/app/tests/integration python -c "import os,sys,pg_guard; sys.exit(0 if pg_guard.is_isolated_runner(os.environ) else 1)" \
  || { echo "refusing: not the isolated runner (needs /.dockerenv, PGHOST=db, PGPORT=5432, random run token in both marker vars)"; exit 2; }
pip install --user --quiet -r requirements-dev.txt >/dev/null 2>&1 || { echo "pip install failed"; exit 2; }
export PATH="$HOME/.local/bin:$PATH" PYTHONDONTWRITEBYTECODE=1

echo "### auth pre-check (a developer .env must not switch auth off)"
python -c "import app.main as m; d = m.container.identity.auth_disabled; print('AUTH_DISABLED =', d); raise SystemExit(1 if d else 0)" \
  || { echo "refusing: AUTH_DISABLED is true or app import failed; auth/RBAC tests would be meaningless"; exit 2; }

echo "### apply migrations 013+ to anzma (same as compose 'migrate')"
python scripts/apply_migrations.py || exit 2

echo "### create per-gate databases as copies of migrated anzma"
python - <<'PY' || exit 2
# standalone test-harness SQL (CREATE DATABASE ... TEMPLATE needs autocommit on "postgres"); owner-approved script entry candidate (step 20 slice 2)
import os, psycopg
c = psycopg.connect(host="db", port=5432, dbname="postgres", user=os.environ["PGUSER"],
                    password=os.environ["PGPASSWORD"], autocommit=True)
for name in ["anzma_e2_it", "anzma_e3_it", "anzma_e4a_it", "anzma_e4b_it", "anzma_e5_it", "anzma_g3_template",
             "anzma_account_tokens_test", "anzma_admin_api_test", "anzma_personal_access_test",
             "anzma_dashboard_builder_test", "anzma_g1_it", "anzma_char_it"]:
    c.execute(f'CREATE DATABASE "{name}" TEMPLATE "anzma"')
    print("created", name)
PY

I=tests/integration
PT=(python -m pytest -p no:cacheprovider -q -rfEs --continue-on-collection-errors)
GRP=$(mktemp -d); ORDER=()
# start NAME cmd... : run in the background, log to $GRP/NAME.log, exit code to $GRP/NAME.rc (timeout 25 min; shell functions run without timeout)
MAXJOBS=${ANZMA_TEST_JOBS:-4}   # Docker Desktop VM here has ~3.8 GB: 14 concurrent app processes crashed it
start() { local n=$1; shift; ORDER+=("$n"); while [ "$(jobs -rp | wc -l)" -ge "$MAXJOBS" ]; do wait -n; done; ( if declare -F "$1" >/dev/null; then "$@"; else timeout 1500 "$@"; fi > "$GRP/$n.log" 2>&1; echo $? > "$GRP/$n.rc" ) & }

# Files with their own gate database / opt-in env run as their own group; everything else is the "main" group.
SEPARATE=(test_freshness_admin test_freshness_schema test_freshness_job test_freshness_gaps test_source_liveness
          test_freshness_api test_asset_state test_account_tokens test_admin_api test_personal_access
          test_dashboard_builder_api test_multibuilding_g4 test_connector_checkpoint_e2e test_g1_connected_chat
          test_data_integrity test_day2_integration test_frontend_api
          test_tool_runner_sql test_devices_offline_frequency_sql test_maintenance_candidates_sql
          test_identity_lock_sql test_doors_after_hours_sql)
IGN=(); for f in "${SEPARATE[@]}"; do IGN+=(--ignore=$I/$f.py); done

start A_main        env PGDATABASE=anzma "${PT[@]}" $I "${IGN[@]}"
# the DB-per-test SQL files are independent of each other (each test creates its own database): split for speed
start A_sql1        env PGDATABASE=anzma "${PT[@]}" $I/test_tool_runner_sql.py $I/test_identity_lock_sql.py
start A_sql2        env PGDATABASE=anzma "${PT[@]}" $I/test_devices_offline_frequency_sql.py $I/test_doors_after_hours_sql.py
start A_sql3        env PGDATABASE=anzma "${PT[@]}" $I/test_maintenance_candidates_sql.py
start A_e2          env PGDATABASE=anzma ANZMA_E2_TEST_DATABASE=anzma_e2_it "${PT[@]}" $I/test_freshness_admin.py $I/test_freshness_schema.py
start A_e3          env PGDATABASE=anzma ANZMA_E3_TEST_DATABASE=anzma_e3_it "${PT[@]}" $I/test_freshness_job.py
start A_e4a         env PGDATABASE=anzma ANZMA_E4A_TEST_DATABASE=anzma_e4a_it "${PT[@]}" $I/test_freshness_gaps.py
start A_e4b         env PGDATABASE=anzma ANZMA_E4B_TEST_DATABASE=anzma_e4b_it "${PT[@]}" $I/test_source_liveness.py
start A_e5          env PGDATABASE=anzma ANZMA_E5_TEST_DATABASE=anzma_e5_it "${PT[@]}" $I/test_freshness_api.py
start A_g3          env PGDATABASE=anzma ANZMA_G3_TEMPLATE_DATABASE=anzma_g3_template "${PT[@]}" $I/test_asset_state.py
start B_account_tokens  env PGDATABASE=anzma_account_tokens_test ANZMA_ACCOUNT_TOKENS_TESTS=1 "${PT[@]}" $I/test_account_tokens.py
start C_admin_api       env PGDATABASE=anzma_admin_api_test ANZMA_ADMIN_API_TESTS=1 "${PT[@]}" $I/test_admin_api.py
start D_personal_access env PGDATABASE=anzma_personal_access_test ANZMA_PERSONAL_ACCESS_TESTS=1 "${PT[@]}" $I/test_personal_access.py
start E_dashboard_builder env PGDATABASE=anzma_dashboard_builder_test ANZMA_DASHBOARD_TEST_DATABASE=1 "${PT[@]}" $I/test_dashboard_builder_api.py
for f in test_data_integrity test_day2_integration test_frontend_api; do   # scripts, not pytest modules
  start G_$f python $I/$f.py
done

# G1: the Core API runs as a process inside this container (the connector e2e test hard-codes
# http://127.0.0.1:8000) on the stack's own database anzma_g1_it. Admin user, source, key and mappings
# come from the repo's admin scripts. Secrets live only in this function's environment and are never printed.
g1() {
  set -u
  PW=$(python -c "import secrets; print('Pw-' + secrets.token_hex(16))")
  export PGDATABASE=anzma_g1_it ANZMA_ADMIN_PASSWORD="$PW"
  EMAIL=g1-operator@example.test; SRC=TASK0-G1-REFERENCE
  python scripts/create_first_admin.py --email "$EMAIL" --display-name "G1 operator" --yes || return 2
  KEY=$(python scripts/ingestion_admin.py create-source --source-code $SRC --building-code MAIN-TOWER \
        --connector-name reference-rest --connector-version 1.0 | sed -n 's/^API key (shown once): //p')
  [ -n "$KEY" ] || { echo "no source key"; return 2; }
  for m in door-north-01:ACS-RDR-01 door-south-01:ACS-RDR-02 ahu-03:HVAC-AHU-01 camera-02:CCTV-CAM-01 switch-02:NET-SW-01; do
    python scripts/ingestion_admin.py map-asset --source-code $SRC --external-id "${m%%:*}" --asset-code "${m##*:}" || return 2
  done
  python -m uvicorn app.main:asgi_app --host 127.0.0.1 --port 8000 --log-level warning &
  API=$!; trap 'kill $API 2>/dev/null' EXIT
  for _ in $(seq 1 60); do
    python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/ready', timeout=2)" 2>/dev/null && break
    sleep 1
  done
  TOKEN=$(python scripts/test/login_token.py http://127.0.0.1:8000 "$EMAIL") || return 2
  env ANZMA_G1_E2E_PROJECT=anzma-boxes-it ANZMA_G1_E2E_EXPECTED_PROJECT=anzma-boxes-it \
      ANZMA_G1_E2E_SOURCE_CODE=$SRC ANZMA_G1_E2E_SOURCE_KEY="$KEY" \
      ANZMA_TEST_CORE_URL=http://127.0.0.1:8000 ANZMA_TEST_OPERATOR_TOKEN="$TOKEN" \
      "${PT[@]}" $I/test_connector_checkpoint_e2e.py $I/test_g1_connected_chat.py
}
start G1_core_api g1

# Characterisation tests (step 4 routes/, step 5 chat/): own database anzma_char_it, auth ON (pre-check above), tests seed their own users.
start H_characterisation env PGDATABASE=anzma_char_it ANZMA_CHARACTERISATION_TESTS=1 "${PT[@]}" tests/characterisation

wait
FAILED=0
for n in "${ORDER[@]}"; do
  rc=$(cat "$GRP/$n.rc" 2>/dev/null || echo 99)
  echo "### RUN $n  (exit=$rc)"; cat "$GRP/$n.log"
  [ "$rc" = 0 ] || FAILED=1
done
echo "### RUN F multibuilding_g4: NOT RUN (needs the H0 dump anzma_H0_20261118_1956.dump, not available; see docs/v02/TEST_COMMANDS.md)"
echo "### SUMMARY"
for n in "${ORDER[@]}"; do echo "RUN $n exit=$(cat "$GRP/$n.rc" 2>/dev/null || echo 99)"; done
echo "### DONE failed=$FAILED"
exit $FAILED
