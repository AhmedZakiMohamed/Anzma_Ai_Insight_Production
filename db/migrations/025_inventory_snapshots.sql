-- 025_inventory_snapshots.sql
-- T2 Core Inventory: immutable storage of connector inventory snapshots (contract inventory/1.1), with scope, evidence
-- origin, coverage and an evidence DIGEST (never raw evidence names or ids), plus one scope-aware authority pointer.
--
-- Rules this schema enforces (docs/BLACK_BOX_ARCHITECTURE.md, inventory section):
--   * snapshots, their issues, assets and points are append-only (UPDATE and DELETE are refused by trigger);
--   * a snapshot is 'observed' unless the Core promotion rule (code, not SQL) made it authoritative for ONE scope;
--   * only local_server scope can be authoritative in this phase (CHECK below); a site-wide pointer cannot exist;
--   * the authority pointer is keyed by (source, evidence_origin, scope): lab and live never share a pointer;
--   * nothing here touches assets, asset_external_ids or connector_discovered_assets: absence from a snapshot can
--     never retire, merge or delete an existing asset.
-- Also adds the credential scope 'ingest:inventory' (no existing credential has it: a key must be issued with it).
BEGIN;

ALTER TABLE source_credentials DROP CONSTRAINT IF EXISTS source_credentials_scopes_check;
ALTER TABLE source_credentials ADD CONSTRAINT source_credentials_scopes_check
    CHECK (scopes <@ ARRAY['ingest:telemetry','ingest:event','ingest:state','ingest:inventory']::text[]);

CREATE TABLE IF NOT EXISTS inventory_snapshots (
    snapshot_pk        BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source_id          BIGINT NOT NULL REFERENCES data_sources(source_id) ON DELETE RESTRICT,
    snapshot_id        TEXT NOT NULL CHECK (length(snapshot_id) BETWEEN 1 AND 128),
    contract_version   TEXT NOT NULL CHECK (contract_version = 'inventory/1.1'),
    connector_id       TEXT NOT NULL,
    connector_version  TEXT NOT NULL,
    generated_at       TIMESTAMPTZ NOT NULL,
    received_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    evidence_origin    TEXT NOT NULL CHECK (evidence_origin IN ('lab_restored_backup','live_customer_site')),
    scope              TEXT NOT NULL CHECK (scope IN ('local_server','site_wide')),
    complete           BOOLEAN NOT NULL,
    local_coverage     TEXT NOT NULL CHECK (local_coverage IN ('complete','incomplete')),
    site_coverage      TEXT NOT NULL CHECK (site_coverage IN ('complete','incomplete','not_assessed')),
    content_hash       TEXT NOT NULL CHECK (content_hash ~ '^sha256:[0-9a-f]{64}$'),
    evidence_digest    TEXT CHECK (evidence_digest IS NULL OR evidence_digest ~ '^sha256:[0-9a-f]{64}$'),
    asset_count        INTEGER NOT NULL CHECK (asset_count >= 0),
    point_count        INTEGER NOT NULL CHECK (point_count >= 0),
    authority          TEXT NOT NULL CHECK (authority IN ('observed','authoritative_local')),
    authority_reason   TEXT NOT NULL CHECK (authority_reason ~ '^[a-z0-9_]{1,64}$'),
    UNIQUE (source_id, snapshot_id),
    -- a snapshot can only ever have been authoritative for local scope, and only when it was complete
    CHECK (authority = 'observed' OR (scope = 'local_server' AND complete AND local_coverage = 'complete')),
    CHECK (NOT complete OR local_coverage = 'complete'),
    CHECK (scope <> 'local_server' OR site_coverage <> 'complete')
);
CREATE INDEX IF NOT EXISTS idx_inventory_snapshots_source_recent
    ON inventory_snapshots(source_id, evidence_origin, generated_at DESC, snapshot_pk DESC);

CREATE TABLE IF NOT EXISTS inventory_snapshot_issues (
    snapshot_pk  BIGINT NOT NULL REFERENCES inventory_snapshots(snapshot_pk) ON DELETE RESTRICT,
    kind         TEXT NOT NULL CHECK (kind ~ '^[a-z][a-z0-9_]{0,31}$'),
    code         TEXT NOT NULL CHECK (code ~ '^[A-Za-z0-9_:.-]{1,64}$'),
    issue_count  INTEGER NOT NULL CHECK (issue_count >= 1),
    PRIMARY KEY (snapshot_pk, kind, code)
);

CREATE TABLE IF NOT EXISTS inventory_snapshot_assets (
    snapshot_pk         BIGINT NOT NULL REFERENCES inventory_snapshots(snapshot_pk) ON DELETE RESTRICT,
    external_id         TEXT NOT NULL CHECK (length(external_id) BETWEEN 1 AND 128),
    asset_type          TEXT NOT NULL,
    name                TEXT,
    parent_external_id  TEXT,
    location            TEXT,
    metadata            JSONB,
    PRIMARY KEY (snapshot_pk, external_id)
);

CREATE TABLE IF NOT EXISTS inventory_snapshot_points (
    snapshot_pk        BIGINT NOT NULL REFERENCES inventory_snapshots(snapshot_pk) ON DELETE RESTRICT,
    external_id        TEXT NOT NULL CHECK (length(external_id) BETWEEN 1 AND 128),
    asset_external_id  TEXT NOT NULL,
    data_type          TEXT NOT NULL,
    name               TEXT,
    unit               TEXT,
    metadata           JSONB,
    PRIMARY KEY (snapshot_pk, external_id)
);

-- One authority pointer per (source, origin, scope). The CHECK makes a site-wide pointer impossible in this phase.
CREATE TABLE IF NOT EXISTS inventory_authority (
    source_id        BIGINT NOT NULL REFERENCES data_sources(source_id) ON DELETE RESTRICT,
    evidence_origin  TEXT NOT NULL CHECK (evidence_origin IN ('lab_restored_backup','live_customer_site')),
    scope            TEXT NOT NULL CHECK (scope = 'local_server'),
    snapshot_pk      BIGINT NOT NULL REFERENCES inventory_snapshots(snapshot_pk) ON DELETE RESTRICT,
    promoted_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (source_id, evidence_origin, scope)
);

CREATE OR REPLACE FUNCTION inventory_append_only() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION '% is append-only (inventory snapshots are immutable)', TG_TABLE_NAME
        USING ERRCODE = 'integrity_constraint_violation';
END;
$$ LANGUAGE plpgsql;

DO $$
DECLARE t TEXT;
BEGIN
    FOREACH t IN ARRAY ARRAY['inventory_snapshots','inventory_snapshot_issues','inventory_snapshot_assets','inventory_snapshot_points']
    LOOP
        EXECUTE format('DROP TRIGGER IF EXISTS %I ON %I', t || '_immutable', t);
        EXECUTE format('CREATE TRIGGER %I BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION inventory_append_only()',
                       t || '_immutable', t);
    END LOOP;
END $$;

INSERT INTO schema_migrations(version) VALUES ('025_inventory_snapshots')
ON CONFLICT (version) DO NOTHING;

COMMIT;
