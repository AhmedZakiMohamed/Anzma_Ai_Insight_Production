-- 026_connector_manifests.sql
-- G2: adapter manifests live in Core, registered by the runtime / provisioning, so Core never reads connector files from disk.
--   * connector_manifests: one validated connector-manifest/1.0 document per (adapter id, version). Capabilities and the validated
--     document are stored as JSON. No secret is ever stored here (the manifest names capabilities and modes, never credentials).
--   * registered rows are never edited: a second registration of the same (id, version) is a replay when the content is equal
--     and a conflict otherwise (the box decides; the primary key makes a silent overwrite impossible).
-- Also adds the credential scope 'ingest:manifest' (no existing credential has it: a key must be issued with it).
BEGIN;

ALTER TABLE source_credentials DROP CONSTRAINT IF EXISTS source_credentials_scopes_check;
ALTER TABLE source_credentials ADD CONSTRAINT source_credentials_scopes_check
    CHECK (scopes <@ ARRAY['ingest:telemetry','ingest:event','ingest:state','ingest:inventory','ingest:manifest']::text[]);

CREATE TABLE IF NOT EXISTS connector_manifests (
    adapter_id               TEXT NOT NULL CHECK (adapter_id ~ '^[a-z0-9][a-z0-9._-]{1,127}$'),
    version                  TEXT NOT NULL CHECK (version ~ '^[0-9]+\.[0-9]+\.[0-9]+$'),
    api_contract             TEXT NOT NULL CHECK (api_contract = 'connector-manifest/1.0'),
    vendor                   TEXT NOT NULL CHECK (length(vendor) BETWEEN 1 AND 80),
    capabilities             JSONB NOT NULL CHECK (jsonb_typeof(capabilities) = 'array'),
    manifest                 JSONB NOT NULL CHECK (jsonb_typeof(manifest) = 'object'),
    registered_at            TIMESTAMPTZ NOT NULL DEFAULT now(),
    registered_by_source_id  BIGINT REFERENCES data_sources(source_id) ON DELETE RESTRICT,
    PRIMARY KEY (adapter_id, version)
);

INSERT INTO schema_migrations(version) VALUES ('026_connector_manifests')
ON CONFLICT (version) DO NOTHING;

COMMIT;
