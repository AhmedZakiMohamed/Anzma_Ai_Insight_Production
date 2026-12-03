-- Persist per-user dashboard layouts and optional per-role defaults.
-- Additive and idempotent; 019_account_tokens is already in use.
BEGIN;

CREATE TABLE IF NOT EXISTS dashboard_layouts (
    dashboard_layout_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id             BIGINT REFERENCES users(user_id) ON DELETE CASCADE,
    role_id             BIGINT REFERENCES roles(role_id) ON DELETE CASCADE,
    layout_json         JSONB NOT NULL CHECK (jsonb_typeof(layout_json) = 'object'),
    schema_version      SMALLINT NOT NULL DEFAULT 1 CHECK (schema_version = 1),
    created_by          BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT ck_dashboard_layouts_one_owner CHECK (num_nonnulls(user_id, role_id) = 1)
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_dashboard_layouts_user
    ON dashboard_layouts(user_id) WHERE user_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_dashboard_layouts_role
    ON dashboard_layouts(role_id) WHERE role_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_dashboard_layouts_updated
    ON dashboard_layouts(updated_at DESC);

INSERT INTO schema_migrations(version) VALUES ('020_dashboard_layouts')
ON CONFLICT (version) DO NOTHING;
COMMIT;
