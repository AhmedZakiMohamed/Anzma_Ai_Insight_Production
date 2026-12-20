-- Multiple dashboards per user (Phase 1): independent, named dashboards with their own layout.
-- Additive and idempotent. dashboard_layouts (020) is NOT changed: its per-user rows are COPIED once into `dashboards`
-- and its role-default rows keep serving role defaults exactly as before. Nothing here drops, truncates or rewrites data.
--
-- Re-running this file is harmless: every legacy row carries migrated_from_layout_id (unique), and the name and
-- one-default-per-owner indexes make a second copy conflict, so ON CONFLICT DO NOTHING copies nothing twice.
-- (A user-deleted "My dashboard" whose legacy row still exists would be copied again by a MANUAL re-run; the migration
-- runner never re-runs a recorded version.)
BEGIN;

CREATE TABLE IF NOT EXISTS dashboards (
    dashboard_id            BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    owner_user_id           BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    name                    TEXT NOT NULL,
    description             TEXT,
    is_default              BOOLEAN NOT NULL DEFAULT false,
    layout_json             JSONB NOT NULL,
    schema_version          SMALLINT NOT NULL DEFAULT 1,
    migrated_from_layout_id BIGINT REFERENCES dashboard_layouts(dashboard_layout_id) ON DELETE SET NULL,
    created_by              BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT ck_dashboards_name CHECK (char_length(name) BETWEEN 1 AND 80 AND name = btrim(name)),
    CONSTRAINT ck_dashboards_description CHECK (description IS NULL OR char_length(description) <= 200),
    CONSTRAINT ck_dashboards_layout_object CHECK (jsonb_typeof(layout_json) = 'object'),
    CONSTRAINT ck_dashboards_schema_version CHECK (schema_version = 1)
);

-- A name is unique per owner, ignoring case. Exactly one default per owner. A legacy row is copied at most once.
CREATE UNIQUE INDEX IF NOT EXISTS uq_dashboards_owner_name
    ON dashboards(owner_user_id, lower(name));
CREATE UNIQUE INDEX IF NOT EXISTS uq_dashboards_owner_default
    ON dashboards(owner_user_id) WHERE is_default;
CREATE UNIQUE INDEX IF NOT EXISTS uq_dashboards_migrated_from
    ON dashboards(migrated_from_layout_id) WHERE migrated_from_layout_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_dashboards_owner_updated
    ON dashboards(owner_user_id, updated_at DESC);

-- Legacy copy: each user's existing layout becomes that user's first (default) dashboard, JSON copied verbatim.
-- Users who never saved a layout get no row: they keep following their role default, as today.
INSERT INTO dashboards (owner_user_id, name, is_default, layout_json, schema_version,
                        migrated_from_layout_id, created_by, created_at, updated_at)
SELECT dl.user_id, 'My dashboard', true, dl.layout_json, dl.schema_version,
       dl.dashboard_layout_id, dl.created_by, dl.created_at, dl.updated_at
  FROM dashboard_layouts dl
 WHERE dl.user_id IS NOT NULL
 ORDER BY dl.dashboard_layout_id
ON CONFLICT DO NOTHING;

INSERT INTO schema_migrations(version) VALUES ('028_dashboards')
ON CONFLICT (version) DO NOTHING;
COMMIT;
