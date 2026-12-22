-- 031_inventory_v13_labels.sql
-- Inventory contract inventory/1.3 (connector labels, additive over 1.2; docs/INGESTION_CONTRACT.md section 11.2): the snapshot
-- store accepts contract_version 'inventory/1.3' and keeps what the connector says each node is. All six columns are NULL for
-- 1.1 and 1.2 assets ("not stated"); nothing is rewritten or backfilled. Re-running is safe.
BEGIN;

ALTER TABLE inventory_snapshot_assets ADD COLUMN IF NOT EXISTS role     TEXT;
ALTER TABLE inventory_snapshot_assets ADD COLUMN IF NOT EXISTS system   TEXT;
ALTER TABLE inventory_snapshot_assets ADD COLUMN IF NOT EXISTS category TEXT;
ALTER TABLE inventory_snapshot_assets ADD COLUMN IF NOT EXISTS safety   BOOLEAN;
ALTER TABLE inventory_snapshot_assets ADD COLUMN IF NOT EXISTS number   TEXT;
ALTER TABLE inventory_snapshot_assets ADD COLUMN IF NOT EXISTS vendor   TEXT;

ALTER TABLE inventory_snapshots DROP CONSTRAINT IF EXISTS inventory_snapshots_contract_version_check;   -- the name 028 gave it
ALTER TABLE inventory_snapshots ADD CONSTRAINT inventory_snapshots_contract_version_check
    CHECK (contract_version IN ('inventory/1.1','inventory/1.2','inventory/1.3'));

INSERT INTO schema_migrations(version) VALUES ('031_inventory_v13_labels')
ON CONFLICT (version) DO NOTHING;

COMMIT;
