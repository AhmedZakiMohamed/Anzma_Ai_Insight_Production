-- 034_asset_link_origin.sql
-- Charts stage 2 (docs/plans/specs/charts/design.md): who made each asset link. 'manual' = by hand (every earlier row), 'discovery' /
-- 'discovery_test' = created from a source's inventory (live / test data). Rows stay append-only (015). Additive; re-running is safe.
BEGIN;

ALTER TABLE asset_external_ids ADD COLUMN IF NOT EXISTS origin TEXT NOT NULL DEFAULT 'manual'
    CHECK (origin IN ('manual', 'discovery', 'discovery_test'));

INSERT INTO schema_migrations(version) VALUES ('034_asset_link_origin')
ON CONFLICT (version) DO NOTHING;

COMMIT;
