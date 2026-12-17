-- 027_discovery.sql
-- Discovery box (slice 1): stored discovery runs, the raw nodes each run received, the logical tree each run produced, and an
-- audit line per run ("auto-approved by discovery").
--   * additive only: new tables, no existing table, row or constraint is touched;
--   * one full tree is stored per run, so a node that disappeared is carried forward with status 'missing' and nothing is
--     ever deleted (the box decides; no UPDATE or DELETE is issued by Core code);
--   * the audit holds counts only, never node ids, names or paths.
BEGIN;

CREATE TABLE IF NOT EXISTS discovery_runs (
    run_id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source_id      BIGINT NOT NULL REFERENCES data_sources(source_id) ON DELETE RESTRICT,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    complete       BOOLEAN NOT NULL,
    node_count     INTEGER NOT NULL CHECK (node_count >= 0),
    new_count      INTEGER NOT NULL CHECK (new_count >= 0),
    changed_count  INTEGER NOT NULL CHECK (changed_count >= 0),
    missing_count  INTEGER NOT NULL CHECK (missing_count >= 0),
    gap_count      INTEGER NOT NULL CHECK (gap_count >= 0),     -- (node, reason) pairs
    returned_count INTEGER NOT NULL DEFAULT 0 CHECK (returned_count >= 0)
);
CREATE INDEX IF NOT EXISTS idx_discovery_runs_source_recent ON discovery_runs(source_id, run_id DESC);

CREATE TABLE IF NOT EXISTS discovery_raw_nodes (
    run_id              BIGINT NOT NULL REFERENCES discovery_runs(run_id) ON DELETE RESTRICT,
    external_id         TEXT NOT NULL CHECK (length(external_id) BETWEEN 1 AND 128),
    parent_external_id  TEXT CHECK (parent_external_id IS NULL OR length(parent_external_id) BETWEEN 1 AND 128),
    vendor_type         TEXT NOT NULL CHECK (length(vendor_type) BETWEEN 1 AND 2048),
    name                TEXT CHECK (name IS NULL OR length(name) <= 2048),
    path                TEXT CHECK (path IS NULL OR length(path) <= 2048),
    point_count         INTEGER NOT NULL CHECK (point_count >= 0),
    listing_complete    BOOLEAN NOT NULL,
    PRIMARY KEY (run_id, external_id)
);

CREATE TABLE IF NOT EXISTS discovery_tree_nodes (
    run_id              BIGINT NOT NULL REFERENCES discovery_runs(run_id) ON DELETE RESTRICT,
    external_id         TEXT NOT NULL CHECK (length(external_id) BETWEEN 1 AND 128),
    parent_external_id  TEXT CHECK (parent_external_id IS NULL OR length(parent_external_id) BETWEEN 1 AND 128),
    kind                TEXT NOT NULL CHECK (kind ~ '^[a-z_]{1,32}$'),
    confidence          NUMERIC(4,3) NOT NULL CHECK (confidence BETWEEN 0 AND 1),
    status              TEXT NOT NULL CHECK (status IN ('active','missing')),
    gap_reasons         TEXT[] NOT NULL DEFAULT '{}' CHECK (gap_reasons <@ ARRAY['orphan_parent_missing','parent_cycle',
                            'discovery_incomplete','no_data','unmapped_points']::text[]),   -- every reason that applies
    vendor_type         TEXT NOT NULL CHECK (length(vendor_type) BETWEEN 1 AND 2048),
    name                TEXT CHECK (name IS NULL OR length(name) <= 2048),
    path                TEXT CHECK (path IS NULL OR length(path) <= 2048),
    point_count         INTEGER NOT NULL CHECK (point_count >= 0),
    PRIMARY KEY (run_id, external_id)
);

CREATE TABLE IF NOT EXISTS discovery_audit (
    audit_id    BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id      BIGINT NOT NULL REFERENCES discovery_runs(run_id) ON DELETE RESTRICT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    actor       TEXT NOT NULL CHECK (length(actor) BETWEEN 1 AND 64),
    action      TEXT NOT NULL CHECK (action ~ '^[a-z_]{1,64}$'),
    message     TEXT NOT NULL CHECK (length(message) BETWEEN 1 AND 256),
    counts      JSONB NOT NULL CHECK (jsonb_typeof(counts) = 'object')
);
CREATE INDEX IF NOT EXISTS idx_discovery_audit_run ON discovery_audit(run_id);

INSERT INTO schema_migrations(version) VALUES ('027_discovery')
ON CONFLICT (version) DO NOTHING;

COMMIT;
