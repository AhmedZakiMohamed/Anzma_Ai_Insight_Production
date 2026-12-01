-- Task 1 Identity Lock (D1, D2). Additive + idempotent. No rows are read or rewritten.
BEGIN;

-- A) asset_external_ids is append-only (INSERT stays allowed).
CREATE OR REPLACE FUNCTION guard_asset_external_ids_append_only() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'asset_external_ids is append-only: % is not allowed (source_id=%, external_id=%)',
        TG_OP, OLD.source_id, OLD.external_id USING ERRCODE = '23000';
END;
$$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS trg_asset_external_ids_append_only ON asset_external_ids;
CREATE TRIGGER trg_asset_external_ids_append_only
    BEFORE UPDATE OR DELETE ON asset_external_ids
    FOR EACH ROW EXECUTE FUNCTION guard_asset_external_ids_append_only();

-- B) buildings.building_code: NULL -> value once; afterwards no change and no clearing.
--    Same-value UPDATE is a no-op and stays allowed (register-building is idempotent).
CREATE OR REPLACE FUNCTION guard_building_code_immutable() RETURNS trigger AS $$
BEGIN
    IF OLD.building_code IS NOT NULL AND NEW.building_code IS DISTINCT FROM OLD.building_code THEN
        RAISE EXCEPTION 'buildings.building_code is immutable once assigned (building_id=%)', OLD.building_id
            USING ERRCODE = '23000';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS trg_buildings_code_immutable ON buildings;
CREATE TRIGGER trg_buildings_code_immutable
    BEFORE UPDATE OF building_code ON buildings
    FOR EACH ROW EXECUTE FUNCTION guard_building_code_immutable();

-- C) data_sources: only source_code and building_id are locked.
--    max_backdate_days, last_* columns (written by ingestion) and status stay editable.
CREATE OR REPLACE FUNCTION guard_data_source_identity() RETURNS trigger AS $$
BEGIN
    IF NEW.source_code IS DISTINCT FROM OLD.source_code OR NEW.building_id IS DISTINCT FROM OLD.building_id THEN
        RAISE EXCEPTION 'data_sources.source_code and building_id are immutable (source_id=%)', OLD.source_id
            USING ERRCODE = '23000';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS trg_data_sources_identity_immutable ON data_sources;
CREATE TRIGGER trg_data_sources_identity_immutable
    BEFORE UPDATE OF source_code, building_id ON data_sources
    FOR EACH ROW EXECUTE FUNCTION guard_data_source_identity();

-- D) Persisted external identifier (nullable; legacy rows stay NULL; no FK/unique/backfill).
ALTER TABLE event_records           ADD COLUMN IF NOT EXISTS external_id TEXT;
ALTER TABLE equipment_state_records ADD COLUMN IF NOT EXISTS external_id TEXT;

INSERT INTO schema_migrations(version) VALUES ('015_identity_lock')
ON CONFLICT (version) DO NOTHING;

COMMIT;