-- Personal per-user RBAC role plus database-enforced critical permission and audit guards.
-- Additive/idempotent. The legacy 016_managed_identity_rbac schema remains for connector audit references;
-- migrations 017-020 create the current users/roles/session/token/dashboard schema used below.
BEGIN;

ALTER TABLE roles ADD COLUMN IF NOT EXISTS personal_user_id BIGINT;
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='fk_roles_personal_user') THEN
        ALTER TABLE roles ADD CONSTRAINT fk_roles_personal_user
            FOREIGN KEY (personal_user_id) REFERENCES users(user_id) ON DELETE CASCADE;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='ck_personal_roles_not_system') THEN
        ALTER TABLE roles ADD CONSTRAINT ck_personal_roles_not_system
            CHECK (personal_user_id IS NULL OR NOT is_system);
    END IF;
END $$;
CREATE UNIQUE INDEX IF NOT EXISTS uq_roles_personal_user
    ON roles(personal_user_id) WHERE personal_user_id IS NOT NULL;

CREATE OR REPLACE FUNCTION guard_personal_role_assignment() RETURNS trigger AS $$
DECLARE v_owner BIGINT;
BEGIN
    SELECT personal_user_id INTO v_owner FROM roles WHERE role_id=NEW.role_id;
    IF v_owner IS NOT NULL AND v_owner <> NEW.user_id THEN
        RAISE EXCEPTION 'Personal role % belongs to user %', NEW.role_id, v_owner USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS trg_personal_role_assignment ON user_roles;
CREATE TRIGGER trg_personal_role_assignment
    BEFORE INSERT OR UPDATE OF user_id,role_id ON user_roles
    FOR EACH ROW EXECUTE FUNCTION guard_personal_role_assignment();

CREATE OR REPLACE FUNCTION guard_personal_role_owner_change() RETURNS trigger AS $$
BEGIN
    IF OLD.personal_user_id IS NOT NULL AND NEW.personal_user_id IS DISTINCT FROM OLD.personal_user_id THEN
        RAISE EXCEPTION 'Personal role % owner is immutable', OLD.role_id USING ERRCODE='23514';
    END IF;
    IF NEW.personal_user_id IS NOT NULL AND EXISTS (
        SELECT 1 FROM user_roles WHERE role_id=NEW.role_id AND user_id<>NEW.personal_user_id
    ) THEN
        RAISE EXCEPTION 'Cannot make role % personal while it is assigned to another user', NEW.role_id
            USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS trg_personal_role_owner_change ON roles;
CREATE TRIGGER trg_personal_role_owner_change
    BEFORE UPDATE OF personal_user_id ON roles
    FOR EACH ROW EXECUTE FUNCTION guard_personal_role_owner_change();

CREATE OR REPLACE FUNCTION guard_administrator_core_permissions() RETURNS trigger AS $$
DECLARE v_admin_role BIGINT;
BEGIN
    SELECT role_id INTO v_admin_role FROM roles WHERE is_system AND name='Administrator';
    IF TG_OP IN ('DELETE','UPDATE') AND OLD.role_id=v_admin_role
       AND OLD.permission_code IN ('users.manage','roles.manage')
       AND (TG_OP='DELETE' OR NEW.role_id IS DISTINCT FROM OLD.role_id
            OR NEW.permission_code IS DISTINCT FROM OLD.permission_code) THEN
        RAISE EXCEPTION 'Administrator must retain users.manage and roles.manage'
            USING ERRCODE='23514';
    END IF;
    IF TG_OP='DELETE' THEN RETURN OLD; END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS trg_administrator_core_permissions ON role_permissions;
CREATE TRIGGER trg_administrator_core_permissions
    BEFORE DELETE OR UPDATE ON role_permissions
    FOR EACH ROW EXECUTE FUNCTION guard_administrator_core_permissions();

-- Establish the invariant for databases whose Administrator role predates this guard.
INSERT INTO role_permissions(role_id,permission_code)
SELECT r.role_id,p.permission_code
  FROM roles r CROSS JOIN permissions p
 WHERE r.is_system AND r.name='Administrator'
   AND p.permission_code IN ('users.manage','roles.manage')
ON CONFLICT DO NOTHING;

CREATE OR REPLACE FUNCTION reject_rbac_truncate() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'TRUNCATE is not allowed on RBAC permission/scope tables; use audited row changes'
        USING ERRCODE='23514';
END;
$$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS trg_role_permissions_no_truncate ON role_permissions;
CREATE TRIGGER trg_role_permissions_no_truncate BEFORE TRUNCATE ON role_permissions
    FOR EACH STATEMENT EXECUTE FUNCTION reject_rbac_truncate();
DROP TRIGGER IF EXISTS trg_role_scopes_no_truncate ON role_scopes;
CREATE TRIGGER trg_role_scopes_no_truncate BEFORE TRUNCATE ON role_scopes
    FOR EACH STATEMENT EXECUTE FUNCTION reject_rbac_truncate();

CREATE OR REPLACE FUNCTION audit_role_permission_change() RETURNS trigger AS $$
DECLARE
    v_role_id BIGINT;
    v_permission TEXT;
    v_personal_user BIGINT;
    v_before JSONB;
    v_after JSONB;
    v_actor_id BIGINT;
    v_actor_email TEXT;
BEGIN
    IF TG_OP='DELETE' THEN
        v_role_id:=OLD.role_id; v_permission:=OLD.permission_code;
        v_before:=jsonb_build_object('permission_code',OLD.permission_code); v_after:=NULL;
    ELSIF TG_OP='UPDATE' THEN
        IF NEW.role_id IS NOT DISTINCT FROM OLD.role_id AND NEW.permission_code IS NOT DISTINCT FROM OLD.permission_code THEN
            RETURN NEW;
        END IF;
        v_role_id:=NEW.role_id; v_permission:=NEW.permission_code;
        v_before:=jsonb_build_object('role_id',OLD.role_id,'permission_code',OLD.permission_code);
        v_after:=jsonb_build_object('role_id',NEW.role_id,'permission_code',NEW.permission_code);
    ELSE
        v_role_id:=NEW.role_id; v_permission:=NEW.permission_code;
        v_before:=NULL; v_after:=jsonb_build_object('permission_code',NEW.permission_code);
    END IF;
    SELECT personal_user_id INTO v_personal_user FROM roles WHERE role_id=v_role_id;
    v_actor_id:=NULLIF(current_setting('anzma.audit_actor_user_id',true),'')::BIGINT;
    v_actor_email:=COALESCE(NULLIF(current_setting('anzma.audit_actor_email',true),''),session_user);
    INSERT INTO audit_log(actor_user_id,actor_email,action,target_type,target_id,detail)
    VALUES (v_actor_id,v_actor_email,'role.permission_changed',
            CASE WHEN v_personal_user IS NULL THEN 'role' ELSE 'user' END,
            COALESCE(v_personal_user,v_role_id)::TEXT,
            jsonb_build_object('role_id',v_role_id,'target_user_id',v_personal_user,
                'permission_code',v_permission,'operation',lower(TG_OP),'before',v_before,'after',v_after));
    IF TG_OP='DELETE' THEN RETURN OLD; END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS trg_audit_role_permission_change ON role_permissions;
CREATE TRIGGER trg_audit_role_permission_change
    AFTER INSERT OR UPDATE OR DELETE ON role_permissions
    FOR EACH ROW EXECUTE FUNCTION audit_role_permission_change();

CREATE OR REPLACE FUNCTION audit_role_scope_change() RETURNS trigger AS $$
DECLARE
    v_role_id BIGINT;
    v_personal_user BIGINT;
    v_before JSONB;
    v_after JSONB;
    v_actor_id BIGINT;
    v_actor_email TEXT;
BEGIN
    IF TG_OP='DELETE' THEN
        v_role_id:=OLD.role_id;
        v_before:=jsonb_build_object('building_id',OLD.building_id,'system_type_code',OLD.system_type_code); v_after:=NULL;
    ELSIF TG_OP='UPDATE' THEN
        IF NEW.role_id IS NOT DISTINCT FROM OLD.role_id AND NEW.building_id IS NOT DISTINCT FROM OLD.building_id
           AND NEW.system_type_code IS NOT DISTINCT FROM OLD.system_type_code THEN RETURN NEW; END IF;
        v_role_id:=NEW.role_id;
        v_before:=jsonb_build_object('role_id',OLD.role_id,'building_id',OLD.building_id,'system_type_code',OLD.system_type_code);
        v_after:=jsonb_build_object('role_id',NEW.role_id,'building_id',NEW.building_id,'system_type_code',NEW.system_type_code);
    ELSE
        v_role_id:=NEW.role_id; v_before:=NULL;
        v_after:=jsonb_build_object('building_id',NEW.building_id,'system_type_code',NEW.system_type_code);
    END IF;
    SELECT personal_user_id INTO v_personal_user FROM roles WHERE role_id=v_role_id;
    v_actor_id:=NULLIF(current_setting('anzma.audit_actor_user_id',true),'')::BIGINT;
    v_actor_email:=COALESCE(NULLIF(current_setting('anzma.audit_actor_email',true),''),session_user);
    INSERT INTO audit_log(actor_user_id,actor_email,action,target_type,target_id,detail)
    VALUES (v_actor_id,v_actor_email,'role.scope_changed',
            CASE WHEN v_personal_user IS NULL THEN 'role' ELSE 'user' END,
            COALESCE(v_personal_user,v_role_id)::TEXT,
            jsonb_build_object('role_id',v_role_id,'target_user_id',v_personal_user,
                'operation',lower(TG_OP),'before',v_before,'after',v_after));
    IF TG_OP='DELETE' THEN RETURN OLD; END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS trg_audit_role_scope_change ON role_scopes;
CREATE TRIGGER trg_audit_role_scope_change
    AFTER INSERT OR UPDATE OR DELETE ON role_scopes
    FOR EACH ROW EXECUTE FUNCTION audit_role_scope_change();

INSERT INTO schema_migrations(version) VALUES ('021_personal_user_access')
ON CONFLICT (version) DO NOTHING;
COMMIT;
