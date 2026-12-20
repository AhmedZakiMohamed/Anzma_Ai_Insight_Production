-- Dashboard sharing (Phase 3): grants to users or roles (view or edit), a per-user default dashboard, a layout version for
-- conflict detection, and the dashboard.share permission.
-- Additive and idempotent. Nothing here drops, truncates or rewrites existing data: dashboards, dashboard_layouts (role
-- defaults) and every layout stay exactly as they are. Old code ignores the new objects, so rolling back loses nothing.
--
-- * dashboards.version        layout version, +1 on every layout write. Used as the "expected version" of a save.
-- * dashboard_grants          who else may open (view) or change the layout (edit) of a dashboard. The owner is not a grant.
-- * dashboard_user_prefs      each user's own default dashboard (decision D8). When a user has no row, the owner flag
--                             dashboards.is_default still decides, exactly as in Phase 1 and 2.
-- * dashboard.share           permission to share one's own dashboards. Seeded to every role that already holds
--                             dashboard.customize (a view-only role has no customize, so it does not get it).
BEGIN;

ALTER TABLE dashboards ADD COLUMN IF NOT EXISTS version INTEGER NOT NULL DEFAULT 1;
ALTER TABLE dashboards DROP CONSTRAINT IF EXISTS ck_dashboards_version;
ALTER TABLE dashboards ADD CONSTRAINT ck_dashboards_version CHECK (version >= 1);

CREATE TABLE IF NOT EXISTS dashboard_grants (
    grant_id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    dashboard_id     BIGINT NOT NULL REFERENCES dashboards(dashboard_id) ON DELETE CASCADE,
    grantee_user_id  BIGINT REFERENCES users(user_id) ON DELETE CASCADE,
    grantee_role_id  BIGINT REFERENCES roles(role_id) ON DELETE CASCADE,
    access           TEXT NOT NULL,
    granted_by       BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT ck_dashboard_grants_access CHECK (access IN ('view', 'edit')),
    CONSTRAINT ck_dashboard_grants_one_grantee CHECK ((grantee_user_id IS NULL) <> (grantee_role_id IS NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_dashboard_grants_user
    ON dashboard_grants(dashboard_id, grantee_user_id) WHERE grantee_user_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_dashboard_grants_role
    ON dashboard_grants(dashboard_id, grantee_role_id) WHERE grantee_role_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_dashboard_grants_user ON dashboard_grants(grantee_user_id) WHERE grantee_user_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_dashboard_grants_role ON dashboard_grants(grantee_role_id) WHERE grantee_role_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS dashboard_user_prefs (
    user_id              BIGINT PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
    default_dashboard_id BIGINT NOT NULL REFERENCES dashboards(dashboard_id) ON DELETE CASCADE,
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT now()
);

INSERT INTO permissions (permission_code, category, description, is_sensitive)
VALUES ('dashboard.share', 'dashboard', 'Share own dashboards with users and roles (view or edit)', false)
ON CONFLICT (permission_code) DO NOTHING;

INSERT INTO role_permissions (role_id, permission_code)
SELECT DISTINCT rp.role_id, 'dashboard.share'
  FROM role_permissions rp
 WHERE rp.permission_code = 'dashboard.customize'
ON CONFLICT DO NOTHING;

INSERT INTO schema_migrations(version) VALUES ('030_dashboard_sharing')
ON CONFLICT (version) DO NOTHING;
COMMIT;
