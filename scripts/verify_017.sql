-- verify_017.sql (DRAFT for review) -- acceptance checks for db/migrations/017_users_roles_rbac.sql.
-- Meant for a DISPOSABLE / freshly migrated database. Nothing is changed permanently:
--   Part 1 is SELECT only. Part 2 writes test rows inside one transaction that ends in ROLLBACK (identity counters of
--   users/roles/audit_log still advance, which is harmless). Part 3 is SELECT only.
--
-- HOW TO RUN (the "run twice" and "nothing else altered" checks need three steps):
--   1) Before applying 017:   psql -d <db> -v snapshot_only=1 -f scripts/verify_017.sql > before.txt
--   2) Apply it twice:        python scripts/apply_migrations.py                       (ledger-driven; second run is a no-op)
--                             psql -v ON_ERROR_STOP=1 -d <db> -f db/migrations/017_users_roles_rbac.sql   (force the 2nd real run)
--                             both runs must finish with no error.
--   3) Verify:                psql -d <db> -f scripts/verify_017.sql          (every status must be OK)
--   4) Snapshot again:        psql -d <db> -v snapshot_only=1 -f scripts/verify_017.sql > after.txt
--                             diff before.txt after.txt  -> must show NO difference (nothing existing was altered).
-- Part 1 seed checks describe a FRESH apply of all migrations (030 and 036 add permissions to the 017 roles): they fail if an
-- administrator already edited a system role's permissions.
-- Part 2's last-administrator tests are SKIPPED (not passed) if an active administrator already exists.
\set ON_ERROR_STOP on

\if :{?snapshot_only}
\else

-- ===== Part 1: structure and seed data (read-only) =================================================================
WITH expected_perms(role_name, perms) AS (VALUES
  ('Administrator', ARRAY['dashboard.view','dashboard.customize','incidents.view','incidents.ack','incidents.resolve',
                          'alerts.view','alerts.explain','alerts.run_detection','equipment.view','chat.use','analytics.run',
                          'sources.view','sources.manage','connectors.test','users.manage','roles.manage','audit.view',
                          'dashboard.share','teams.manage','tickets.create','tickets.view']),
  ('Operation',     ARRAY['dashboard.view','dashboard.customize','incidents.view','incidents.ack','incidents.resolve',
                          'alerts.view','alerts.explain','alerts.run_detection','equipment.view','chat.use','analytics.run',
                          'dashboard.share','tickets.create','tickets.view']),
  ('Security',      ARRAY['dashboard.view','dashboard.customize','incidents.view','incidents.ack','alerts.view',
                          'alerts.explain','equipment.view','chat.use','analytics.run','dashboard.share','tickets.view']),
  ('Maintenance',   ARRAY['dashboard.view','dashboard.customize','incidents.view','incidents.ack','incidents.resolve',
                          'alerts.view','alerts.explain','equipment.view','chat.use','analytics.run',
                          'dashboard.share','tickets.create','tickets.view']),
  ('Technical',     ARRAY['dashboard.view','dashboard.customize','incidents.view','alerts.view','alerts.explain',
                          'equipment.view','chat.use','analytics.run','sources.view','connectors.test',
                          'dashboard.share','tickets.create','tickets.view']),
  ('Executive',     ARRAY['dashboard.view','dashboard.customize','analytics.run','dashboard.share'])),
expected_scopes(role_name, scope) AS (VALUES
  ('Administrator','*'),('Operation','*'),('Security','ACCESS_CONTROL,CCTV'),
  ('Maintenance','HVAC'),('Technical','*'),('Executive','*')),
actual_perms AS (
  SELECT r.name AS role_name, array_agg(rp.permission_code ORDER BY rp.permission_code) AS perms
    FROM roles r JOIN role_permissions rp ON rp.role_id = r.role_id
   WHERE r.is_system GROUP BY r.name),
actual_scopes AS (
  SELECT r.name AS role_name,
         string_agg(CASE WHEN s.building_id IS NULL THEN '' ELSE 'B' || s.building_id || ':' END
                    || coalesce(s.system_type_code, '*'), ',' ORDER BY s.system_type_code NULLS FIRST) AS scope
    FROM roles r JOIN role_scopes s ON s.role_id = r.role_id
   WHERE r.is_system GROUP BY r.name),
checks(n, check_name, expected, actual) AS (
            SELECT 1,  'new tables present (users, permissions, roles, role_permissions, user_roles, role_scopes, audit_log)', '7',
                   (SELECT count(*) FROM information_schema.tables WHERE table_schema='public' AND table_name IN
                     ('users','permissions','roles','role_permissions','user_roles','role_scopes','audit_log'))::text
  UNION ALL SELECT 2,  'permissions in catalogue', '21', (SELECT count(*) FROM permissions)::text
  UNION ALL SELECT 3,  'sensitive permissions', 'audit.view,connectors.test,roles.manage,sources.manage,teams.manage,users.manage',
                   coalesce((SELECT string_agg(permission_code, ',' ORDER BY permission_code) FROM permissions WHERE is_sensitive), '')
  UNION ALL SELECT 4,  'system roles', '6', (SELECT count(*) FROM roles WHERE is_system)::text
  UNION ALL SELECT 5,  'system role names', 'Administrator,Executive,Maintenance,Operation,Security,Technical',
                   coalesce((SELECT string_agg(name, ',' ORDER BY name) FROM roles WHERE is_system), '')
  UNION ALL SELECT 6,  'role_permissions rows of system roles (21+14+11+13+13+4)', '76',
                   (SELECT count(*) FROM role_permissions rp JOIN roles r USING (role_id) WHERE r.is_system)::text
  UNION ALL SELECT 7,  'system roles whose permission set differs from the brief', '0',
                   (SELECT count(*) FROM expected_perms e LEFT JOIN actual_perms a USING (role_name)
                     WHERE a.perms IS DISTINCT FROM (SELECT array_agg(x ORDER BY x) FROM unnest(e.perms) x))::text
  UNION ALL SELECT 8,  'system roles whose scope differs from the brief', '0',
                   (SELECT count(*) FROM expected_scopes e LEFT JOIN actual_scopes a USING (role_name)
                     WHERE a.scope IS DISTINCT FROM e.scope)::text
  UNION ALL SELECT 9,  'role_scopes rows of system roles (1+1+2+1+1+1)', '7',
                   (SELECT count(*) FROM role_scopes s JOIN roles r USING (role_id) WHERE r.is_system)::text
  UNION ALL SELECT 10, 'schema_migrations contains 017_users_roles_rbac (exactly once)', '1',
                   (SELECT count(*) FROM schema_migrations WHERE version = '017_users_roles_rbac')::text
  UNION ALL SELECT 11, 'guard triggers present and enabled', '4',
                   (SELECT count(*) FROM pg_trigger WHERE NOT tgisinternal AND tgenabled = 'O' AND tgname IN
                     ('trg_audit_log_append_only','trg_roles_system_protect','trg_user_roles_last_admin','trg_users_last_admin'))::text
  UNION ALL SELECT 12, 'role names duplicated case-insensitively', '0',
                   (SELECT count(*) - count(DISTINCT lower(name)) FROM roles)::text
  UNION ALL SELECT 13, 'role_scopes foreign keys to buildings and system_types', '2',
                   (SELECT count(*) FROM pg_constraint WHERE contype = 'f' AND conrelid = 'role_scopes'::regclass
                       AND confrelid IN ('buildings'::regclass, 'system_types'::regclass))::text
  UNION ALL SELECT 14, 'supporting indexes present', '4',
                   (SELECT count(*) FROM pg_indexes WHERE schemaname='public' AND indexname IN
                     ('idx_user_roles_role','idx_role_scopes_role','idx_audit_log_occurred_at','idx_audit_log_actor_time'))::text
  UNION ALL SELECT 15, 'system roles with NO role_scopes rows (= no access)', '0',
                   (SELECT count(*) FROM roles r WHERE r.is_system AND NOT EXISTS (SELECT 1 FROM role_scopes s WHERE s.role_id = r.role_id))::text
)
SELECT n, check_name, expected, actual, CASE WHEN actual = expected THEN 'OK' ELSE 'FAIL' END AS status
  FROM checks
UNION ALL
SELECT 99, 'OVERALL (structure and seed)', 'all OK', '', CASE WHEN bool_and(actual = expected) THEN 'OK' ELSE 'FAIL' END
  FROM checks
ORDER BY n;

-- ===== Part 2: behaviour tests (everything is rolled back at the end) ===============================================
BEGIN;

CREATE TEMP TABLE v017_results (
    n          INT GENERATED ALWAYS AS IDENTITY,
    check_name TEXT NOT NULL,
    expected   TEXT NOT NULL,
    actual     TEXT NOT NULL
);

-- Runs one statement in a sub-transaction that is ALWAYS undone, and reports what happened:
--   'allowed' | 'blocked:<SQLSTATE>' | 'no rows matched' (a test that touched nothing proves nothing).
CREATE FUNCTION pg_temp.v017_try(p_sql TEXT) RETURNS TEXT LANGUAGE plpgsql AS $fn$
DECLARE v_rows BIGINT;
BEGIN
    BEGIN
        EXECUTE p_sql;
        GET DIAGNOSTICS v_rows = ROW_COUNT;
        IF v_rows = 0 THEN
            RAISE EXCEPTION 'v017 no rows' USING ERRCODE = 'P0098';
        END IF;
        RAISE EXCEPTION 'v017 rollback marker' USING ERRCODE = 'P0099';
    EXCEPTION
        WHEN SQLSTATE 'P0099' THEN RETURN 'allowed';
        WHEN SQLSTATE 'P0098' THEN RETURN 'no rows matched';
        WHEN OTHERS THEN RETURN 'blocked:' || SQLSTATE;
    END;
END
$fn$;

DO $do$
DECLARE
    v_admin_role   BIGINT;
    v_exec_role    BIGINT;
    v_custom_role  BIGINT;
    v_admin1       BIGINT;
    v_admin2       BIGINT;
    v_active_admins INT;
    v_scope_rows   BIGINT;
    v_status       TEXT;
BEGIN
    SELECT role_id INTO v_admin_role FROM roles WHERE is_system AND name = 'Administrator';
    SELECT role_id INTO v_exec_role  FROM roles WHERE is_system AND name = 'Executive';

    -- 2a) system role protection
    INSERT INTO v017_results(check_name, expected, actual) VALUES
      ('delete a system role',                       'blocked:23000', pg_temp.v017_try(format('DELETE FROM roles WHERE role_id = %s', v_exec_role))),
      ('rename a system role',                       'blocked:23000', pg_temp.v017_try(format('UPDATE roles SET name = ''Renamed'' WHERE role_id = %s', v_exec_role))),
      ('clear is_system on a system role',           'blocked:23000', pg_temp.v017_try(format('UPDATE roles SET is_system = false WHERE role_id = %s', v_exec_role))),
      ('edit a system role description (allowed)',   'allowed',       pg_temp.v017_try(format('UPDATE roles SET description = ''x'' WHERE role_id = %s', v_exec_role))),
      ('edit a system role permissions (allowed)',   'allowed',       pg_temp.v017_try(format('DELETE FROM role_permissions WHERE role_id = %s AND permission_code = ''analytics.run''', v_exec_role)));

    -- 2b) custom roles, scopes (NULL = all, empty = nothing), name uniqueness
    INSERT INTO roles(name, description) VALUES ('v017-custom', 'test') RETURNING role_id INTO v_custom_role;
    SELECT count(*) INTO v_scope_rows FROM role_scopes WHERE role_id = v_custom_role;
    INSERT INTO v017_results(check_name, expected, actual) VALUES
      ('custom role has no scope rows => no access (empty is not "all")', '0', v_scope_rows::text),
      ('delete a custom role (allowed)',             'allowed',       pg_temp.v017_try(format('DELETE FROM roles WHERE role_id = %s', v_custom_role))),
      ('role name unique case-insensitively',        'blocked:23505', pg_temp.v017_try('INSERT INTO roles(name) VALUES (''ADMINISTRATOR'')'));
    INSERT INTO role_scopes(role_id, building_id, system_type_code) VALUES (v_custom_role, NULL, NULL);
    INSERT INTO v017_results(check_name, expected, actual) VALUES
      ('duplicate (role, NULL, NULL) scope (NULLS NOT DISTINCT)', 'blocked:23505',
          pg_temp.v017_try(format('INSERT INTO role_scopes(role_id, building_id, system_type_code) VALUES (%s, NULL, NULL)', v_custom_role))),
      ('scope with unknown system type code',        'blocked:23503',
          pg_temp.v017_try(format('INSERT INTO role_scopes(role_id, building_id, system_type_code) VALUES (%s, NULL, ''NOPE'')', v_custom_role)));

    -- 2c) users constraints and defaults
    INSERT INTO users(email, display_name) VALUES ('v017-default@example.invalid', 'V017 Default') RETURNING status INTO v_status;
    INSERT INTO v017_results(check_name, expected, actual) VALUES
      ('new user defaults to status pending',        'pending',       v_status),
      ('uppercase email rejected',                   'blocked:23514', pg_temp.v017_try('INSERT INTO users(email, display_name) VALUES (''V017@EXAMPLE.INVALID'', ''x'')')),
      ('oidc user without external_subject rejected','blocked:23514', pg_temp.v017_try('INSERT INTO users(email, display_name, auth_provider) VALUES (''v017-sso@example.invalid'', ''x'', ''oidc'')')),
      ('unknown status rejected',                    'blocked:23514', pg_temp.v017_try('INSERT INTO users(email, display_name, status) VALUES (''v017-st@example.invalid'', ''x'', ''banned'')'));

    -- 2d) audit_log is append-only
    INSERT INTO audit_log(actor_email, action) VALUES ('v017@example.invalid', 'v017.test');
    INSERT INTO v017_results(check_name, expected, actual) VALUES
      ('update an audit_log row',                    'blocked:23000', pg_temp.v017_try('UPDATE audit_log SET action = ''x'' WHERE action = ''v017.test''')),
      ('delete an audit_log row',                    'blocked:23000', pg_temp.v017_try('DELETE FROM audit_log WHERE action = ''v017.test'''));

    -- 2e) last administrator (needs a database with no active administrator yet)
    SELECT count(*) INTO v_active_admins
      FROM users u WHERE u.status = 'active'
       AND EXISTS (SELECT 1 FROM user_roles ur WHERE ur.user_id = u.user_id AND ur.role_id = v_admin_role);
    IF v_active_admins > 0 THEN
        INSERT INTO v017_results(check_name, expected, actual)
        VALUES ('last-administrator checks', 'run on a database with no active administrator',
                'SKIP: ' || v_active_admins || ' active administrator(s) already exist');
    ELSE
        INSERT INTO users(email, display_name, status) VALUES ('v017-admin1@example.invalid', 'V017 Admin 1', 'active') RETURNING user_id INTO v_admin1;
        INSERT INTO user_roles(user_id, role_id) VALUES (v_admin1, v_admin_role);
        INSERT INTO v017_results(check_name, expected, actual) VALUES
          ('one active admin: remove Administrator role', 'blocked:23000', pg_temp.v017_try(format('DELETE FROM user_roles WHERE user_id = %s AND role_id = %s', v_admin1, v_admin_role))),
          ('one active admin: delete the user',           'blocked:23000', pg_temp.v017_try(format('DELETE FROM users WHERE user_id = %s', v_admin1))),
          ('one active admin: set disabled',              'blocked:23000', pg_temp.v017_try(format('UPDATE users SET status = ''disabled'' WHERE user_id = %s', v_admin1))),
          ('one active admin: set pending',               'blocked:23000', pg_temp.v017_try(format('UPDATE users SET status = ''pending'' WHERE user_id = %s', v_admin1)));

        -- a second administrator who is only PENDING does not count
        INSERT INTO users(email, display_name, status) VALUES ('v017-admin2@example.invalid', 'V017 Admin 2', 'pending') RETURNING user_id INTO v_admin2;
        INSERT INTO user_roles(user_id, role_id) VALUES (v_admin2, v_admin_role);
        INSERT INTO v017_results(check_name, expected, actual) VALUES
          ('second admin is only pending: still blocked', 'blocked:23000', pg_temp.v017_try(format('DELETE FROM user_roles WHERE user_id = %s AND role_id = %s', v_admin1, v_admin_role)));

        -- once the second administrator is active, the first can leave
        UPDATE users SET status = 'active' WHERE user_id = v_admin2;
        INSERT INTO v017_results(check_name, expected, actual) VALUES
          ('two active admins: remove role from one (allowed)', 'allowed', pg_temp.v017_try(format('DELETE FROM user_roles WHERE user_id = %s AND role_id = %s', v_admin1, v_admin_role))),
          ('two active admins: delete one (allowed)',          'allowed', pg_temp.v017_try(format('DELETE FROM users WHERE user_id = %s', v_admin1))),
          ('two active admins: disable one (allowed)',         'allowed', pg_temp.v017_try(format('UPDATE users SET status = ''disabled'' WHERE user_id = %s', v_admin1)));
    END IF;
END
$do$;

SELECT n, check_name, expected, actual,
       CASE WHEN actual LIKE 'SKIP%' THEN 'SKIP' WHEN actual = expected THEN 'OK' ELSE 'FAIL' END AS status
  FROM v017_results
UNION ALL
SELECT 99, 'OVERALL (behaviour)', 'all OK', '',
       CASE WHEN bool_or(actual <> expected AND actual NOT LIKE 'SKIP%') THEN 'FAIL'
            WHEN bool_or(actual LIKE 'SKIP%') THEN 'INCOMPLETE' ELSE 'OK' END
  FROM v017_results
ORDER BY n;

ROLLBACK;

\endif

-- ===== Part 3: fingerprint of everything that is NOT part of 017 (read-only) =======================================
-- Run before and after applying 017 (step 1 and 3 above); the output must be identical. The 7 new tables and
-- schema_migrations row counts are excluded on purpose (017 adds one ledger row). New functions are not in scope.
WITH new_tables(name) AS (VALUES ('users'),('permissions'),('roles'),('role_permissions'),('user_roles'),('role_scopes'),('audit_log')),
existing AS (
  SELECT c.oid, c.relname, c.relkind
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
   WHERE n.nspname = 'public' AND c.relkind IN ('r','p','v','m')
     AND c.relname NOT IN (SELECT name FROM new_tables)),
parts AS (
  SELECT 'columns' AS part,
         e.relname::text || '.' || a.attname::text || ':' || format_type(a.atttypid, a.atttypmod) || ':' || a.attnotnull::text
         || ':' || a.attidentity::text || ':' || a.attgenerated::text || ':' || coalesce(pg_get_expr(d.adbin, d.adrelid), '') AS item
    FROM existing e
    JOIN pg_attribute a ON a.attrelid = e.oid AND a.attnum > 0 AND NOT a.attisdropped
    LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
  UNION ALL
  SELECT 'constraints', e.relname::text || '.' || k.conname::text || ':' || pg_get_constraintdef(k.oid)
    FROM existing e JOIN pg_constraint k ON k.conrelid = e.oid
  UNION ALL
  SELECT 'indexes', pg_get_indexdef(i.indexrelid)
    FROM existing e JOIN pg_index i ON i.indrelid = e.oid
  UNION ALL
  SELECT 'triggers', pg_get_triggerdef(t.oid)
    FROM existing e JOIN pg_trigger t ON t.tgrelid = e.oid AND NOT t.tgisinternal
  UNION ALL
  SELECT 'view_definitions', e.relname::text || ':' || pg_get_viewdef(e.oid)
    FROM existing e WHERE e.relkind IN ('v','m'))
SELECT part, count(*) AS objects, md5(string_agg(item, E'\n' ORDER BY item)) AS fingerprint
  FROM parts GROUP BY part ORDER BY part;

SELECT c.relname AS table_name,
       (xpath('/row/n/text()', query_to_xml(format('SELECT count(*) AS n FROM public.%I', c.relname), false, true, '')))[1]::text AS row_count
  FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
 WHERE n.nspname = 'public' AND c.relkind = 'r'
   AND c.relname NOT IN ('users','permissions','roles','role_permissions','user_roles','role_scopes','audit_log','schema_migrations')
 ORDER BY c.relname;