-- 033_discovery_labels.sql
-- Step B (docs/plans/specs/connector-labels/step-b-design.md): Discovery keeps the connector's labels on the nodes of each run
-- (NULL = unlabelled; runs made before this stay NULL), and one settings row per item holds what a run does not: an engineer's
-- placement and safety confirmation, and the Anzma number of an unnumbered building or floor. Additive; re-running is safe.
BEGIN;

ALTER TABLE discovery_raw_nodes ADD COLUMN IF NOT EXISTS labels JSONB CHECK (labels IS NULL OR jsonb_typeof(labels) = 'object');
ALTER TABLE discovery_tree_nodes ADD COLUMN IF NOT EXISTS labels JSONB CHECK (labels IS NULL OR jsonb_typeof(labels) = 'object');

CREATE TABLE IF NOT EXISTS discovery_item_settings (
    source_id           BIGINT NOT NULL REFERENCES data_sources(source_id) ON DELETE RESTRICT,
    test_data           BOOLEAN NOT NULL,                -- test and live data never share a row
    external_id         TEXT NOT NULL CHECK (length(external_id) BETWEEN 1 AND 128),
    parent_source_id    BIGINT REFERENCES data_sources(source_id) ON DELETE RESTRICT,
    parent_external_id  TEXT CHECK (parent_external_id IS NULL OR length(parent_external_id) BETWEEN 1 AND 128),
    system              TEXT CHECK (system IS NULL OR length(system) BETWEEN 1 AND 128),
    placed_by           BIGINT,                          -- users.user_id (no FK: identity is another box's table)
    placed_at           TIMESTAMPTZ,
    safety_confirmed_by BIGINT,
    safety_confirmed_at TIMESTAMPTZ,
    assigned_number     TEXT CHECK (assigned_number IS NULL OR assigned_number ~ '^[0-9]{1,9}$'),
    PRIMARY KEY (source_id, test_data, external_id),
    CHECK ((parent_source_id IS NULL) = (parent_external_id IS NULL)),
    CHECK ((placed_by IS NULL) = (placed_at IS NULL)),
    CHECK ((safety_confirmed_by IS NULL) = (safety_confirmed_at IS NULL))
);

INSERT INTO schema_migrations(version) VALUES ('033_discovery_labels')
ON CONFLICT (version) DO NOTHING;

COMMIT;
