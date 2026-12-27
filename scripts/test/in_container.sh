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
             "anzma_dashboard_builder_test", "anzma_g1_it", "anzma_char_it",
             "anzma_asset_sync_it", "anzma_asset_create_it", "anzma_replay_it", "anzma_verify_it", "anzma_backup_it", "anzma_restore_src_it", "anzma_users_it", "anzma_g3_parity_it", "anzma_e2e_s1_it"]:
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
          test_freshness_api test_asset_state test_account_tokens test_admin_api test_personal_access test_admin_scope_guard
          test_dashboard_builder_api test_multibuilding_g4 test_connector_checkpoint_e2e test_g1_connected_chat
          test_data_integrity test_day2_integration test_frontend_api
          test_tool_runner_sql test_devices_offline_frequency_sql test_maintenance_candidates_sql
          test_identity_lock_sql test_doors_after_hours_sql
          test_asset_sync_store test_asset_creation test_replay)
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
start D_personal_access env PGDATABASE=anzma_personal_access_test ANZMA_PERSONAL_ACCESS_TESTS=1 "${PT[@]}" $I/test_personal_access.py $I/test_admin_scope_guard.py   # the guard test uses the same gate (ANZMA_PERSONAL_ACCESS_TESTS + this database)
start E_dashboard_builder env PGDATABASE=anzma_dashboard_builder_test ANZMA_DASHBOARD_TEST_DATABASE=1 "${PT[@]}" $I/test_dashboard_builder_api.py
for f in test_data_integrity test_day2_integration test_frontend_api; do   # scripts, not pytest modules
  start G_$f python $I/$f.py
done

start F_asset_sync  env PGDATABASE=anzma_asset_sync_it ANZMA_ASSET_SYNC_TESTS=1 "${PT[@]}" $I/test_asset_sync_store.py
start F_asset_create env PGDATABASE=anzma_asset_create_it ANZMA_ASSET_CREATE_TESTS=1 "${PT[@]}" $I/test_asset_creation.py
start F_replay      env PGDATABASE=anzma_replay_it ANZMA_REPLAY_TESTS=1 "${PT[@]}" $I/test_replay.py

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

# Operator scripts and scenarios, each against its own disposable copy of the migrated database (never "anzma" itself).
# A group fails (rc 1) when a check fails OR a needed tool is missing; nothing here can pass by skipping.
need() { for t in "$@"; do command -v "$t" >/dev/null 2>&1 || { echo "missing in the test image: $t"; return 1; }; done; }
# dbq SQL [PARAM...] : print the first column of the first row (psycopg v3, %s placeholders)
dbq() { python -c 'import os,sys,psycopg; c=psycopg.connect(host=os.environ["PGHOST"],port=os.environ["PGPORT"],dbname=os.environ["PGDATABASE"],user=os.environ["PGUSER"],password=os.environ["PGPASSWORD"]); print(c.execute(sys.argv[1], sys.argv[2:]).fetchone()[0])' "$@"; }

# scripts/verify_schema.sql: tab-separated output (check names contain "|"), last column is the status; checks 27, 29 and OVERALL must be present.
verify_schema() {
  need psql || return 1
  export PGDATABASE=anzma_verify_it
  psql -X -A -t -F $'\t' -v ON_ERROR_STOP=1 -f scripts/verify_schema.sql > "$GRP/verify_schema.out" || { echo "psql failed"; return 1; }
  cat "$GRP/verify_schema.out"
  awk -F '\t' '$NF != "OK" { print "FAILED CHECK: " $0; bad = 1 }
               $1 == 27 || $1 == 29 || $1 == 99 { seen[$1] = 1 }
               END { if (!(seen[27] && seen[29] && seen[99])) { print "check 27, 29 or OVERALL row missing"; bad = 1 } exit bad }' \
    "$GRP/verify_schema.out"
}
start I_verify_schema verify_schema

# scripts/backup_db.sh in host mode against its own database; sidecars, checksum and pg_restore --list must all hold.
backup_db() {
  need pg_dump pg_restore psql sha256sum python3 || return 1
  B=$(mktemp -d) || return 1
  env ANZMA_BACKUP_MODE=host ANZMA_BACKUP_DIR="$B" PGDATABASE=anzma_backup_it bash scripts/backup_db.sh || return 1
  f=$(ls "$B"/anzma_????????_??????.dump 2>/dev/null | head -n 1)
  [ -s "$f" ] && [ -s "$f.sha256" ] && [ -s "$f.rowcounts.txt" ] || { echo "backup or a sidecar is missing/empty in $B"; return 1; }
  (cd "$B" && sha256sum -c "$(basename "$f").sha256") || return 1
  pg_restore --list "$f" > /dev/null || { echo "pg_restore --list rejected the archive"; return 1; }
  [ "$(wc -l < "$f.rowcounts.txt")" -eq 13 ] || { echo "expected 13 row-count lines"; cat "$f.rowcounts.txt"; return 1; }
}
start J_backup_db backup_db

# scripts/restore_verify.sh in host mode: back up its own database, restore into the script's own scratch database
# (anzma_restore_check_<timestamp>, created and dropped by the script), schema + ledger + row counts must all match.
restore_verify() {
  need pg_dump pg_restore psql sha256sum python3 || return 1
  B=$(mktemp -d) || return 1
  export PGDATABASE=anzma_restore_src_it ANZMA_BACKUP_MODE=host ANZMA_BACKUP_DIR="$B"
  bash scripts/backup_db.sh || return 1
  f=$(ls "$B"/anzma_????????_??????.dump 2>/dev/null | head -n 1)
  [ -s "$f" ] || { echo "no backup made"; return 1; }
  bash scripts/restore_verify.sh --backup "$f"
}
start O_restore_verify restore_verify

# scripts/manage_users.py: disable/enable (reset-password needs a terminal, not run). First admin comes from create_first_admin.py.
manage_users() {
  need python || return 1
  export PGDATABASE=anzma_users_it ANZMA_ADMIN_PASSWORD="Pw-$(python -c 'import secrets; print(secrets.token_hex(16))')"
  A=mu-admin@example.test; U=mu-operator@example.test
  python scripts/create_first_admin.py --email "$A" --display-name "MU admin" --yes || return 1
  python scripts/manage_users.py disable-user --email "$A" --yes; rc=$?
  [ "$rc" = 2 ] || { echo "last-administrator guard: expected exit 2, got $rc"; return 1; }
  python - "$U" <<'PY' || return 1
import os, secrets, sys, psycopg
from app.boxes.identity.api import hash_password
c = psycopg.connect(host=os.environ["PGHOST"], port=os.environ["PGPORT"], dbname=os.environ["PGDATABASE"],
                    user=os.environ["PGUSER"], password=os.environ["PGPASSWORD"])
c.execute("INSERT INTO users (email, display_name, password_hash, auth_provider, status) VALUES (%s,'MU operator',%s,'local','active')",
          (sys.argv[1], hash_password("Pw-" + secrets.token_hex(16))))
c.commit()
PY
  python scripts/manage_users.py disable-user --email "$U" --yes || return 1
  [ "$(dbq 'SELECT status FROM users WHERE email=%s' "$U")" = disabled ] || { echo "user not disabled"; return 1; }
  python scripts/manage_users.py enable-user --email "$U" --yes || return 1
  [ "$(dbq 'SELECT status FROM users WHERE email=%s' "$U")" = active ] || { echo "user not re-enabled"; return 1; }
  [ "$(dbq 'SELECT status FROM users WHERE email=%s' "$A")" = active ] || { echo "admin changed by a refused disable"; return 1; }
  [ "$(dbq "SELECT count(*) FROM audit_log WHERE action IN ('user.disabled','user.enabled') AND detail->>'email'=%s" "$U")" = 2 ] \
    || { echo "expected 2 audit rows"; return 1; }
}
start K_manage_users manage_users

# scripts/state_parity_report.py: seeded rows plus the 7 synthetic scenarios (savepoint + rollback); needs a database named anzma_g3_*.
# Exit 0 = no mismatches. (anzma_g3_template is not used: the A_g3 group clones from it.)
start L_state_parity env PGDATABASE=anzma_g3_parity_it python scripts/state_parity_report.py --db anzma_g3_parity_it --scenarios

# scripts/task5_parity_compare.py --static-only (path register, no database); evidence goes to a temp dir (/app is read-only).
start M_task5_static python scripts/task5_parity_compare.py --static-only --out "$GRP/task5_evidence"

# tests/scenarios/e2e_s1.py on its own database, deterministic fallback path (no --llm, so no Ollama); exit 0 = every check passed.
start N_scenario_e2e_s1 env PGDATABASE=anzma_e2e_s1_it python tests/scenarios/e2e_s1.py --db anzma_e2e_s1_it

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
