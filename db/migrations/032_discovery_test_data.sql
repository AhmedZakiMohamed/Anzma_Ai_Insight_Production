-- Discovery remembers that a run was made from test data (lab_restored_backup), so it is never shown as a customer site's.
BEGIN;
ALTER TABLE discovery_runs ADD COLUMN IF NOT EXISTS test_data boolean NOT NULL DEFAULT false;
INSERT INTO schema_migrations(version) VALUES ('032_discovery_test_data') ON CONFLICT (version) DO NOTHING;
COMMIT;
