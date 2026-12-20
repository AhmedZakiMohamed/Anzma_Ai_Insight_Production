-- Independent widget customization (Phase 2): a dashboard layout may now be stored as version 2
-- (widget instance ids, per-widget titles, dashboard-level filters).
-- The only schema change: ck_dashboards_schema_version widens from "= 1" to "IN (1, 2)". layout_json is JSONB, so no data is
-- converted or rewritten here: existing version 1 layouts stay exactly as they are and are upgraded in memory on read and
-- stored as version 2 only when the owner next saves. dashboard_layouts (role defaults) is NOT touched and stays version 1.
-- Re-running this file is harmless (the constraint is dropped and re-added in one transaction).
BEGIN;

ALTER TABLE dashboards DROP CONSTRAINT IF EXISTS ck_dashboards_schema_version;
ALTER TABLE dashboards ADD CONSTRAINT ck_dashboards_schema_version CHECK (schema_version IN (1, 2));

INSERT INTO schema_migrations(version) VALUES ('029_dashboard_layout_v2')
ON CONFLICT (version) DO NOTHING;
COMMIT;
