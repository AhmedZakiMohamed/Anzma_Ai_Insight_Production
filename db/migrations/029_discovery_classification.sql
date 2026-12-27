-- 029_discovery_classification.sql
-- Discovery box (slice 3): one classification run per discovery run and one proposal per node: kind, confidence, reason, state
-- (auto_approved | needs_review | approved | rejected), the safety flag, Core asset candidates and metric suggestions. Discovery only
-- PROPOSES: nothing here references or changes assets, buildings or mappings (building_id is the source's own, read only).
--   * additive only: new tables; no existing table, row or constraint is touched;
--   * a decision UPDATEs one proposal (state, decided_by, decided_at) and writes a discovery_audit row; no other UPDATE;
--   * retention: only classification runs older than the newest 20 per source are deleted (with their proposals), by the box;
--     discovery_tree_nodes / discovery_raw_nodes are never deleted, so a node that went missing is never lost.
-- Re-running is safe (IF NOT EXISTS, ON CONFLICT DO NOTHING).
BEGIN;

CREATE TABLE IF NOT EXISTS discovery_class_runs (
    class_run_id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source_id            BIGINT NOT NULL REFERENCES data_sources(source_id) ON DELETE RESTRICT,
    run_id               BIGINT NOT NULL REFERENCES discovery_runs(run_id) ON DELETE RESTRICT,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    building_id          BIGINT NOT NULL REFERENCES buildings(building_id) ON DELETE RESTRICT,   -- the source's building (proposal)
    multi_building       BOOLEAN NOT NULL,
    node_count           INTEGER NOT NULL CHECK (node_count >= 0),
    auto_approved_count  INTEGER NOT NULL CHECK (auto_approved_count >= 0),
    needs_review_count   INTEGER NOT NULL CHECK (needs_review_count >= 0)
);
CREATE INDEX IF NOT EXISTS idx_discovery_class_runs_source_recent ON discovery_class_runs(source_id, class_run_id DESC);

CREATE TABLE IF NOT EXISTS discovery_proposals (
    proposal_id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    class_run_id        BIGINT NOT NULL REFERENCES discovery_class_runs(class_run_id) ON DELETE RESTRICT,
    external_id         TEXT NOT NULL CHECK (length(external_id) BETWEEN 1 AND 128),
    kind                TEXT NOT NULL CHECK (kind IN ('building','floor','zone','equipment','point','source','folder','unknown')),
    confidence          NUMERIC(4,3) NOT NULL CHECK (confidence BETWEEN 0 AND 1),
    reason              TEXT NOT NULL CHECK (length(reason) BETWEEN 1 AND 512),
    state               TEXT NOT NULL CHECK (state IN ('auto_approved','needs_review','approved','rejected')),
    safety              BOOLEAN NOT NULL,
    asset_candidates    JSONB NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(asset_candidates) = 'array'),   -- [{asset_id, score}]
    metric_suggestions  TEXT[] NOT NULL DEFAULT '{}',
    decided_by          BIGINT,                      -- users.user_id of the decider (no FK: identity is another box's table)
    decided_at          TIMESTAMPTZ,
    UNIQUE (class_run_id, external_id),
    CHECK ((state IN ('approved','rejected')) = (decided_by IS NOT NULL AND decided_at IS NOT NULL)),
    CHECK (NOT safety OR state <> 'auto_approved')   -- a safety-relevant node is never auto-approved
);

INSERT INTO schema_migrations(version) VALUES ('029_discovery_classification')
ON CONFLICT (version) DO NOTHING;

COMMIT;
