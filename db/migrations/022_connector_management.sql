-- 022_connector_management.sql
-- Persist customer-managed connector configuration without storing cleartext credentials.
-- The encryption key is supplied by the deployment and never stored in PostgreSQL.
-- This schema retains foreign keys to app_users from migration 016.
BEGIN;

CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE IF NOT EXISTS connector_source_secrets (
    source_id                       BIGINT PRIMARY KEY REFERENCES data_sources(source_id) ON DELETE RESTRICT,
    connector_id                    TEXT NOT NULL CHECK (length(connector_id) BETWEEN 1 AND 80),
    endpoint_origin                 TEXT NOT NULL CHECK (length(endpoint_origin) BETWEEN 8 AND 512),
    upstream_credential_ciphertext  BYTEA NOT NULL,
    core_credential_ciphertext      BYTEA NOT NULL,
    encryption_key_id               TEXT NOT NULL CHECK (length(encryption_key_id) BETWEEN 1 AND 80),
    created_at                      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at                      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS connector_sync_runs (
    run_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    source_id       BIGINT NOT NULL REFERENCES data_sources(source_id) ON DELETE RESTRICT,
    requested_from  TIMESTAMPTZ NOT NULL,
    requested_to    TIMESTAMPTZ NOT NULL,
    status          TEXT NOT NULL CHECK (status IN ('QUEUED','RUNNING','COMPLETE','INCOMPLETE','FAILED')),
    source_complete BOOLEAN,
    page_count      INTEGER NOT NULL DEFAULT 0 CHECK (page_count >= 0),
    accepted_count  INTEGER NOT NULL DEFAULT 0 CHECK (accepted_count >= 0),
    duplicate_count INTEGER NOT NULL DEFAULT 0 CHECK (duplicate_count >= 0),
    rejected_count  INTEGER NOT NULL DEFAULT 0 CHECK (rejected_count >= 0),
    error_code      TEXT,
    error_message   TEXT,
    requested_by    UUID REFERENCES app_users(user_id) ON DELETE SET NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at      TIMESTAMPTZ,
    finished_at     TIMESTAMPTZ,
    CHECK (requested_to > requested_from)
);
CREATE INDEX IF NOT EXISTS idx_connector_sync_runs_source_recent
    ON connector_sync_runs(source_id, created_at DESC, run_id DESC);
CREATE UNIQUE INDEX IF NOT EXISTS uq_connector_sync_run_one_active
    ON connector_sync_runs(source_id) WHERE status IN ('QUEUED','RUNNING');

CREATE TABLE IF NOT EXISTS connector_discovered_assets (
    source_id          BIGINT NOT NULL REFERENCES data_sources(source_id) ON DELETE RESTRICT,
    external_asset_id  TEXT NOT NULL CHECK (length(external_asset_id) BETWEEN 1 AND 128),
    first_seen_at      TIMESTAMPTZ NOT NULL,
    last_seen_at       TIMESTAMPTZ NOT NULL,
    observation_count  BIGINT NOT NULL DEFAULT 1 CHECK (observation_count > 0),
    discovered_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    approved_asset_id  BIGINT REFERENCES assets(asset_id) ON DELETE RESTRICT,
    mapping_approved_at TIMESTAMPTZ,
    mapping_approved_by UUID REFERENCES app_users(user_id) ON DELETE SET NULL,
    PRIMARY KEY (source_id, external_asset_id),
    CHECK ((approved_asset_id IS NULL) = (mapping_approved_at IS NULL))
);
CREATE INDEX IF NOT EXISTS idx_connector_discovered_assets_pending
    ON connector_discovered_assets(source_id, external_asset_id) WHERE approved_asset_id IS NULL;

CREATE TABLE IF NOT EXISTS connector_setup_audit (
    audit_id       BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    actor_user_id  UUID REFERENCES app_users(user_id) ON DELETE SET NULL,
    source_id      BIGINT REFERENCES data_sources(source_id) ON DELETE RESTRICT,
    action_code    TEXT NOT NULL CHECK (length(action_code) BETWEEN 1 AND 80),
    details        JSONB NOT NULL DEFAULT '{}'::JSONB,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_connector_setup_audit_recent
    ON connector_setup_audit(created_at DESC, audit_id DESC);

INSERT INTO schema_migrations(version) VALUES ('022_connector_management')
ON CONFLICT (version) DO NOTHING;

COMMIT;
