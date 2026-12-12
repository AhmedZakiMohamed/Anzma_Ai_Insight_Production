-- 024_administrator_all_scope_guard.sql
-- The Administrator system role must always keep the "all buildings, all system types" scope, i.e. the
-- (building_id NULL, system_type_code NULL) row in role_scopes. A role with NO scope rows has NO data access
-- (migration 017), and the escalation rule ("grant only scopes you hold") then made restoring it through the API impossible.
-- Same pattern as migration 021's guard_administrator_core_permissions, with one difference: scope code replaces a role's
-- scopes with DELETE-all-then-INSERT inside one transaction (update_role, personal access; the admin API refuses system-role scope edits), so a plain row-level
-- BEFORE DELETE trigger could block legitimate replace-in-one-transaction changes. This guard is a DEFERRABLE INITIALLY DEFERRED constraint trigger:
-- it runs at COMMIT and only asks "does the Administrator role still have the all-scope row?".
-- Other roles are not checked. If the Administrator role itself is gone (ON DELETE CASCADE from roles), there is nothing to
-- guard and the check passes, so cascades are not blocked. TRUNCATE of role_scopes is already refused by migration 021.
-- Idempotent: the row is inserted only when missing; the function is CREATE OR REPLACE; the trigger is dropped and re-created.
-- ROLLBACK NOTE (manual, not run by apply_migrations):
--   DROP TRIGGER IF EXISTS trg_administrator_all_scope ON role_scopes;
--   DROP FUNCTION IF EXISTS guard_administrator_all_scope();
--   DELETE FROM schema_migrations WHERE version='024_administrator_all_scope_guard';
-- (the restored all-scope row is data and stays; removing it again is exactly what this guard exists to prevent.)
BEGIN;

-- Establish the invariant for databases whose Administrator role lost the scope before this guard existed.
INSERT INTO role_scopes(role_id, building_id, system_type_code)
SELECT r.role_id, NULL, NULL
  FROM roles r
 WHERE r.is_system AND r.name='Administrator'
   AND NOT EXISTS (SELECT 1 FROM role_scopes rs
                    WHERE rs.role_id=r.role_id AND rs.building_id IS NULL AND rs.system_type_code IS NULL);

CREATE OR REPLACE FUNCTION guard_administrator_all_scope() RETURNS trigger AS $$
DECLARE v_admin_role BIGINT;
BEGIN
    SELECT role_id INTO v_admin_role FROM roles WHERE is_system AND name='Administrator';
    -- Administrator role absent (not seeded, or deleted with its scope rows by cascade): nothing to guard.
    IF v_admin_role IS NULL THEN RETURN NULL; END IF;
    IF NOT EXISTS (SELECT 1 FROM role_scopes
                    WHERE role_id=v_admin_role AND building_id IS NULL AND system_type_code IS NULL) THEN
        RAISE EXCEPTION 'Administrator must retain the all buildings / all systems scope'
            USING ERRCODE='23514';
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_administrator_all_scope ON role_scopes;
CREATE CONSTRAINT TRIGGER trg_administrator_all_scope
    AFTER DELETE OR UPDATE ON role_scopes
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW
    WHEN (OLD.building_id IS NULL AND OLD.system_type_code IS NULL)
    EXECUTE FUNCTION guard_administrator_all_scope();

INSERT INTO schema_migrations(version) VALUES ('024_administrator_all_scope_guard')
ON CONFLICT (version) DO NOTHING;

COMMIT;
