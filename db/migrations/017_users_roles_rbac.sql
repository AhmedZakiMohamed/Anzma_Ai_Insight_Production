-- 017_users_roles_rbac.sql  (DRAFT for review)  Users, roles, permissions: storage model only.
-- Additive + idempotent. Creates 7 new tables, 2 helper functions + 4 guard functions, 4 triggers and seed data.
-- No existing table, view or row is altered; the only links to existing tables are foreign keys FROM the new
-- role_scopes table TO buildings(building_id) and system_types(code).
-- Numbered 017 because 016 is reserved by someone else. (Note: two files are already numbered 014; not touched here.)
--
-- MODEL
--   * One install per customer: there is no tenant_id. The building is the isolation boundary inside an install.
--   * permissions is a FIXED catalogue seeded below. Admins pick from it (role_permissions has an FK) but cannot invent codes.
--   * A user may hold several roles; effective permissions are the UNION of the roles' permissions.
--   * 'pending' is a user STATUS, not a role. A new user starts pending and sees no data until an admin assigns a role
--     and sets the status to 'active'.
--   * role_scopes rows are (building, system type) pairs; the data scope of a role is the UNION of its rows.
--     NULL in building_id means "all buildings"; NULL in system_type_code means "all system types".
--     A role with NO role_scopes rows has NO access to any data. Empty must never be read as "all" (the API must deny).
--   * Enforcement (checking status, permissions and scopes) happens in the API later. This file only stores the model.
--
-- Foreign key note: system_types' primary key is system_type_id (BIGINT); its natural key is the UNIQUE NOT NULL column
-- `code`. role_scopes.system_type_code therefore references system_types(code), which PostgreSQL accepts for a UNIQUE column.
BEGIN;

-- A) users ----------------------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS users (
    user_id            BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    email              TEXT NOT NULL,
    display_name       TEXT NOT NULL,
    password_hash      TEXT,                                    -- NULL for SSO-only users
    auth_provider      TEXT NOT NULL DEFAULT 'local',
    external_subject   TEXT,                                    -- IdP subject; required when auth_provider <> 'local'
    status             TEXT NOT NULL DEFAULT 'pending',
    expires_at         TIMESTAMPTZ,                             -- time-limited support accounts
    failed_login_count INT NOT NULL DEFAULT 0,
    locked_until       TIMESTAMPTZ,
    last_login_at      TIMESTAMPTZ,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_by         BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    CONSTRAINT uq_users_email UNIQUE (email),
    CONSTRAINT ck_users_email_lowercase CHECK (email = lower(email)),
    CONSTRAINT ck_users_auth_provider CHECK (auth_provider IN ('local','oidc')),
    CONSTRAINT ck_users_status CHECK (status IN ('pending','active','disabled')),
    CONSTRAINT ck_users_external_subject_required CHECK (auth_provider = 'local' OR external_subject IS NOT NULL)
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_users_provider_subject
    ON users(auth_provider, external_subject) WHERE external_subject IS NOT NULL;

-- B) permissions (fixed catalogue) -----------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS permissions (
    permission_code TEXT PRIMARY KEY,
    category        TEXT NOT NULL,
    description     TEXT NOT NULL,
    is_sensitive    BOOLEAN NOT NULL DEFAULT false
);

-- C) roles -----------------------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS roles (
    role_id     BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name        TEXT NOT NULL,
    description TEXT,
    is_system   BOOLEAN NOT NULL DEFAULT false,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_by  BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    CONSTRAINT ck_roles_name_not_blank CHECK (btrim(name) <> '')
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_roles_name_ci ON roles (lower(name));

-- D) role_permissions ------------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS role_permissions (
    role_id         BIGINT NOT NULL REFERENCES roles(role_id) ON DELETE CASCADE,
    permission_code TEXT   NOT NULL REFERENCES permissions(permission_code),
    PRIMARY KEY (role_id, permission_code)
);

-- E) user_roles ------------------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS user_roles (
    user_id     BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    role_id     BIGINT NOT NULL REFERENCES roles(role_id) ON DELETE RESTRICT,
    assigned_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    assigned_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, role_id)
);
CREATE INDEX IF NOT EXISTS idx_user_roles_role ON user_roles(role_id);

-- F) role_scopes (NULL = all; NO rows = no access) --------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS role_scopes (
    scope_id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    role_id          BIGINT NOT NULL REFERENCES roles(role_id) ON DELETE CASCADE,
    building_id      BIGINT REFERENCES buildings(building_id),
    system_type_code TEXT   REFERENCES system_types(code),
    CONSTRAINT uq_role_scopes UNIQUE NULLS NOT DISTINCT (role_id, building_id, system_type_code)
);
CREATE INDEX IF NOT EXISTS idx_role_scopes_role ON role_scopes(role_id);

-- G) audit_log (append-only; see trigger below) -----------------------------------------------------------------------
-- actor_user_id deliberately has NO foreign key: audit rows must survive deletion of the user, and actor_email keeps
-- who it was.
CREATE TABLE IF NOT EXISTS audit_log (
    audit_id      BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    occurred_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    actor_user_id BIGINT,
    actor_email   TEXT,
    action        TEXT NOT NULL,
    target_type   TEXT,
    target_id     TEXT,
    detail        JSONB NOT NULL DEFAULT '{}',
    source_ip     TEXT
);
CREATE INDEX IF NOT EXISTS idx_audit_log_occurred_at ON audit_log(occurred_at);
CREATE INDEX IF NOT EXISTS idx_audit_log_actor_time  ON audit_log(actor_user_id, occurred_at);

-- H) Protections -----------------------------------------------------------------------------------------------------
-- H1) audit_log is append-only (INSERT stays allowed). Row-level only: TRUNCATE is not intercepted.
CREATE OR REPLACE FUNCTION guard_audit_log_append_only() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'audit_log is append-only: % is not allowed (audit_id=%)', TG_OP, OLD.audit_id
        USING ERRCODE = '23000';
END;
$$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS trg_audit_log_append_only ON audit_log;
CREATE TRIGGER trg_audit_log_append_only
    BEFORE UPDATE OR DELETE ON audit_log
    FOR EACH ROW EXECUTE FUNCTION guard_audit_log_append_only();

-- H2) System roles cannot be deleted; their name and is_system cannot change. Description and permissions stay editable.
CREATE OR REPLACE FUNCTION guard_system_roles() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF OLD.is_system THEN
            RAISE EXCEPTION 'System role "%" cannot be deleted (role_id=%)', OLD.name, OLD.role_id
                USING ERRCODE = '23000';
        END IF;
        RETURN OLD;
    END IF;
    IF OLD.is_system THEN
        IF NEW.name IS DISTINCT FROM OLD.name OR NEW.is_system IS DISTINCT FROM OLD.is_system THEN
            RAISE EXCEPTION 'System role "%": name and is_system cannot be changed (role_id=%)', OLD.name, OLD.role_id
                USING ERRCODE = '23000';
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS trg_roles_system_protect ON roles;
CREATE TRIGGER trg_roles_system_protect
    BEFORE UPDATE OR DELETE ON roles
    FOR EACH ROW EXECUTE FUNCTION guard_system_roles();

-- H3) Last administrator: the install must never be left with no ACTIVE user holding the system role "Administrator".
--     Blocks (a) removing/moving that role from the last such user, (b) deleting that user, (c) setting that user to
--     'disabled' or 'pending'. "Active" means users.status = 'active'; expires_at is NOT considered here.
--     Changes that could remove an administrator are serialized with a transaction-level advisory lock so two
--     concurrent sessions cannot each remove a different administrator and together leave none.
CREATE OR REPLACE FUNCTION is_administrator_role(p_role_id BIGINT) RETURNS boolean AS $$
    SELECT EXISTS (SELECT 1 FROM roles WHERE role_id = p_role_id AND is_system AND name = 'Administrator');
$$ LANGUAGE sql;

CREATE OR REPLACE FUNCTION other_active_administrator_exists(p_user_id BIGINT) RETURNS boolean AS $$
    SELECT EXISTS (
        SELECT 1
          FROM user_roles ur
          JOIN roles r ON r.role_id = ur.role_id AND r.is_system AND r.name = 'Administrator'
          JOIN users u ON u.user_id = ur.user_id AND u.status = 'active'
         WHERE ur.user_id <> p_user_id);
$$ LANGUAGE sql;

CREATE OR REPLACE FUNCTION guard_last_administrator_user_roles() RETURNS trigger AS $$
DECLARE
    v_status TEXT;
    v_changes BOOLEAN := true;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        v_changes := NEW.user_id IS DISTINCT FROM OLD.user_id OR NEW.role_id IS DISTINCT FROM OLD.role_id;
    END IF;
    IF v_changes AND is_administrator_role(OLD.role_id) THEN
        PERFORM pg_advisory_xact_lock(hashtext('anzma_last_administrator_guard'));
        SELECT status INTO v_status FROM users WHERE user_id = OLD.user_id;
        IF v_status = 'active' AND NOT other_active_administrator_exists(OLD.user_id) THEN
            RAISE EXCEPTION 'Cannot remove the Administrator role from the last active administrator (user_id=%)', OLD.user_id
                USING ERRCODE = '23000';
        END IF;
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS trg_user_roles_last_admin ON user_roles;
CREATE TRIGGER trg_user_roles_last_admin
    BEFORE DELETE OR UPDATE OF user_id, role_id ON user_roles
    FOR EACH ROW EXECUTE FUNCTION guard_last_administrator_user_roles();

CREATE OR REPLACE FUNCTION guard_last_administrator_users() RETURNS trigger AS $$
DECLARE
    v_leaving BOOLEAN;
BEGIN
    IF TG_OP = 'DELETE' THEN
        v_leaving := (OLD.status = 'active');
    ELSE
        v_leaving := (OLD.status = 'active' AND NEW.status <> 'active');
    END IF;
    IF v_leaving AND EXISTS (SELECT 1 FROM user_roles ur
                              WHERE ur.user_id = OLD.user_id AND is_administrator_role(ur.role_id)) THEN
        PERFORM pg_advisory_xact_lock(hashtext('anzma_last_administrator_guard'));
        IF NOT other_active_administrator_exists(OLD.user_id) THEN
            RAISE EXCEPTION 'Cannot delete, disable or set pending the last active administrator (user_id=%)', OLD.user_id
                USING ERRCODE = '23000';
        END IF;
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS trg_users_last_admin ON users;
CREATE TRIGGER trg_users_last_admin
    BEFORE DELETE OR UPDATE OF status ON users
    FOR EACH ROW EXECUTE FUNCTION guard_last_administrator_users();

-- I) Seed data (idempotent) ------------------------------------------------------------------------------------------
-- I1) Permission catalogue (17).
INSERT INTO permissions (permission_code, category, description, is_sensitive) VALUES
  ('dashboard.view',      'dashboard',      'View the dashboard overview, trends and equipment health', false),
  ('dashboard.customize', 'dashboard',      'Customize own dashboard layout and filters',               false),
  ('incidents.view',      'incidents',      'View incidents',                                           false),
  ('incidents.ack',       'incidents',      'Acknowledge incidents',                                    false),
  ('incidents.resolve',   'incidents',      'Resolve incidents',                                        false),
  ('alerts.view',         'alerts',         'View alerts and their evidence',                           false),
  ('alerts.explain',      'alerts',         'Request AI explanations for alerts',                       false),
  ('alerts.run_detection','alerts',         'Trigger alert detection runs manually',                    false),
  ('equipment.view',      'equipment',      'View equipment status and health',                         false),
  ('chat.use',            'chat',           'Use the AI chat assistant',                                false),
  ('analytics.run',       'analytics',      'Run analytics tools (for example doors after hours, offline frequency)', false),
  ('sources.view',        'sources',        'View data sources and their freshness and liveness',       false),
  ('sources.manage',      'sources',        'Create and change data sources, keys and asset mappings',  true),
  ('connectors.test',     'sources',        'Run connector connectivity tests',                         true),
  ('users.manage',        'administration', 'Create, activate and disable users and assign roles',      true),
  ('roles.manage',        'administration', 'Create and edit roles, their permissions and scopes',      true),
  ('audit.view',          'administration', 'View the audit log',                                       true)
ON CONFLICT (permission_code) DO NOTHING;

-- I2) System roles (6) with their permissions and scopes. A role's permissions and scopes are written ONLY when the
--     role row is newly created, so re-running this file never overwrites edits an administrator made to a system role.
--     DECISION (v0.2): Maintenance is seeded with HVAC only, and FIRE_ALARM is deliberately not added to any
--     system-limited seeded scope (fire alarm is life-safety and not every maintenance team's responsibility).
--     Only the roles scoped to all systems (Administrator, Operation, Technical, Executive) see it by default; an
--     administrator can add FIRE_ALARM to any role's scopes at runtime.
--     OPEN POINT 2: Security can acknowledge but not resolve incidents, and Technical cannot manage sources. To grant
--     those, assign an extra role that carries incidents.resolve or sources.manage (there are no per-user flags).
--     systems = NULL means all system types; building_id is NULL (all buildings) for every seeded scope.
DO $$
DECLARE
    spec      RECORD;
    v_role_id BIGINT;
BEGIN
    FOR spec IN
        SELECT * FROM (VALUES
            ('Administrator', 'Full access to everything, including users, roles and audit.',
                (SELECT array_agg(permission_code) FROM permissions),
                NULL::text[]),
            ('Operation', 'Day-to-day monitoring and incident handling across all systems.',
                ARRAY['dashboard.view','dashboard.customize','incidents.view','incidents.ack','incidents.resolve',
                      'alerts.view','alerts.explain','alerts.run_detection','equipment.view','chat.use',
                      'analytics.run']::text[],
                NULL::text[]),
            ('Security', 'Security operators: access control and CCTV.',
                ARRAY['dashboard.view','dashboard.customize','incidents.view','incidents.ack',
                      'alerts.view','alerts.explain','equipment.view','chat.use','analytics.run']::text[],
                ARRAY['ACCESS_CONTROL','CCTV']::text[]),
            ('Maintenance', 'Maintenance staff: HVAC systems.',
                ARRAY['dashboard.view','dashboard.customize','incidents.view','incidents.ack','incidents.resolve',
                      'alerts.view','alerts.explain','equipment.view','chat.use','analytics.run']::text[],
                ARRAY['HVAC']::text[]),
            ('Technical', 'Technical staff: read access plus data source viewing and connector tests.',
                ARRAY['dashboard.view','dashboard.customize','incidents.view','alerts.view','alerts.explain',
                      'equipment.view','chat.use','analytics.run','sources.view','connectors.test']::text[],
                NULL::text[]),
            ('Executive', 'Executives: dashboard and analytics only.',
                ARRAY['dashboard.view','dashboard.customize','analytics.run']::text[],
                NULL::text[])
        ) AS s(role_name, role_description, perms, systems)
    LOOP
        v_role_id := NULL;
        INSERT INTO roles (name, description, is_system)
        VALUES (spec.role_name, spec.role_description, true)
        ON CONFLICT DO NOTHING
        RETURNING role_id INTO v_role_id;

        IF v_role_id IS NOT NULL THEN
            INSERT INTO role_permissions (role_id, permission_code)
            SELECT v_role_id, p FROM unnest(spec.perms) AS p
            ON CONFLICT DO NOTHING;

            IF spec.systems IS NULL THEN
                INSERT INTO role_scopes (role_id, building_id, system_type_code)
                VALUES (v_role_id, NULL, NULL)
                ON CONFLICT DO NOTHING;
            ELSE
                INSERT INTO role_scopes (role_id, building_id, system_type_code)
                SELECT v_role_id, NULL, st FROM unnest(spec.systems) AS st
                ON CONFLICT DO NOTHING;
            END IF;
        END IF;
    END LOOP;
END $$;
-- No users are created here. The first administrator is created later by a CLI script.

INSERT INTO schema_migrations(version) VALUES ('017_users_roles_rbac')
ON CONFLICT (version) DO NOTHING;

COMMIT;

-- Manual rollback (never run automatically; DESTROYS every user, role, assignment and the audit log):
--   BEGIN;
--   DROP TABLE IF EXISTS user_roles, role_scopes, role_permissions, roles, permissions, users, audit_log;
--   DROP FUNCTION IF EXISTS guard_audit_log_append_only(), guard_system_roles(), guard_last_administrator_user_roles(),
--                           guard_last_administrator_users(), other_active_administrator_exists(BIGINT), is_administrator_role(BIGINT);
--   DELETE FROM schema_migrations WHERE version = '017_users_roles_rbac';
--   COMMIT;