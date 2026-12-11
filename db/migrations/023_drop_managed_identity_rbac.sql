-- 023_drop_managed_identity_rbac.sql
-- R3-3 (step 12, owner-approved 2026-12-11): remove the duplicate identity tables from migration 016. The kept identity
-- model is users / roles / user_sessions / account_tokens (017-021). Nothing in app/ or scripts/ reads or writes these five tables.
-- Dropped WITHOUT CASCADE, children first. Migration 022 has three foreign keys to app_users; they are dropped by name first,
-- so no other object is removed implicitly. If any other object still depends on these tables, DROP TABLE fails and the whole
-- migration rolls back (nothing changes). Data lost: every row of the five dropped tables. The three 022 columns
-- (connector_sync_runs.requested_by, connector_discovered_assets.mapping_approved_by, connector_setup_audit.actor_user_id)
-- keep their values and become plain UUID columns without a foreign key. Not reversible except from a backup.
BEGIN;

ALTER TABLE IF EXISTS connector_sync_runs        DROP CONSTRAINT IF EXISTS connector_sync_runs_requested_by_fkey;
ALTER TABLE IF EXISTS connector_discovered_assets DROP CONSTRAINT IF EXISTS connector_discovered_assets_mapping_approved_by_fkey;
ALTER TABLE IF EXISTS connector_setup_audit      DROP CONSTRAINT IF EXISTS connector_setup_audit_actor_user_id_fkey;

DROP TABLE IF EXISTS app_authorization_audit;
DROP TABLE IF EXISTS app_sessions;
DROP TABLE IF EXISTS app_user_role_grants;
DROP TABLE IF EXISTS app_roles;
DROP TABLE IF EXISTS app_users;

INSERT INTO schema_migrations(version) VALUES ('023_drop_managed_identity_rbac')
ON CONFLICT (version) DO NOTHING;

COMMIT;
