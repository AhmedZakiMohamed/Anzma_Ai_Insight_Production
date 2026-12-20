-- 028_inventory_v12_raw_tree.sql
-- Inventory contract inventory/1.2 (raw tree, additive over 1.1; docs/INGESTION_CONTRACT.md section 11.2): the snapshot store
-- accepts contract_version 'inventory/1.2' and keeps one new per-asset fact, holds_points (the vendor reported value items
-- directly inside the node). It is NULL for every inventory/1.1 asset ("not stated"); nothing is rewritten or backfilled.
-- The inventory_* tables stay append-only (the triggers of 025 are untouched; ADD COLUMN is not an UPDATE).
-- Re-running is safe: the column uses IF NOT EXISTS and the CHECK is dropped and re-added with the same definition.
BEGIN;

ALTER TABLE inventory_snapshot_assets ADD COLUMN IF NOT EXISTS holds_points BOOLEAN;

-- 025 declared the CHECK inline (unnamed); find it by what it checks instead of trusting PostgreSQL's generated name.
DO $$
DECLARE c TEXT;
BEGIN
    FOR c IN SELECT conname FROM pg_constraint
             WHERE conrelid = 'inventory_snapshots'::regclass AND contype = 'c' AND pg_get_constraintdef(oid) LIKE '%contract_version%'
    LOOP
        EXECUTE format('ALTER TABLE inventory_snapshots DROP CONSTRAINT %I', c);
    END LOOP;
END $$;
ALTER TABLE inventory_snapshots ADD CONSTRAINT inventory_snapshots_contract_version_check
    CHECK (contract_version IN ('inventory/1.1','inventory/1.2'));

INSERT INTO schema_migrations(version) VALUES ('028_inventory_v12_raw_tree')
ON CONFLICT (version) DO NOTHING;

COMMIT;
