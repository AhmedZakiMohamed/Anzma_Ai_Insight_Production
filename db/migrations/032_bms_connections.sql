-- 032_bms_connections.sql
-- Guided BMS connection setup (connection phase only): saved connection configurations, their encrypted credentials, and the history
-- of connection tests. Nothing here discovers, classifies, maps or collects anything: a saved connection is a destination plus how to
-- authenticate to it, with the result of the last bounded test.
--
-- * bms_connections.settings          non-secret settings only (host, port, TLS flags, CA file NAME ...). Never a credential.
-- * bms_connections.secret_ciphertext credentials as one JSON object, encrypted with pgcrypto pgp_sym_encrypt (AES-256) under the
--                                     deployment key ANZMA_CONNECTOR_ENCRYPTION_KEY, which is never stored in PostgreSQL (see migration 022).
--                                     NULL for protocols without credentials. Core never returns it; only the connector runtime receives
--                                     the decrypted value, in memory, for one test.
-- * credentials_version               +1 whenever the credential or the user name changes. A failed authentication blocks further tests
--                                     until it changes (protects the building system's account from lock-out by retries).
-- * bms_connection_tests              one row per executed test: stages, outcome, timing. No secret, no vendor text, no host.
-- * Permissions: no new permission. Viewing uses sources.view, testing uses connectors.test, creating/changing/deleting a connection
--   and its credentials uses sources.manage (administrators), all enforced by the existing RBAC route table.
-- Additive and idempotent. Existing data is untouched. Rollback (loses the saved connections):
--   BEGIN; DROP TABLE IF EXISTS bms_connection_tests; DROP TABLE IF EXISTS bms_connections;
--   DELETE FROM schema_migrations WHERE version='032_bms_connections'; COMMIT;
BEGIN;

CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE IF NOT EXISTS bms_connections (
    connection_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name                   TEXT NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 120),
    name_key               TEXT GENERATED ALWAYS AS (lower(btrim(name))) STORED,
    profile_id             TEXT NOT NULL CHECK (length(profile_id) BETWEEN 1 AND 40),
    adapter_id             TEXT NOT NULL CHECK (length(adapter_id) BETWEEN 1 AND 80),
    vendor                 TEXT CHECK (vendor IS NULL OR length(vendor) <= 120),
    product_model          TEXT CHECK (product_model IS NULL OR length(product_model) <= 120),
    building_id            BIGINT REFERENCES buildings(building_id) ON DELETE RESTRICT,
    settings               JSONB NOT NULL DEFAULT '{}'::JSONB,
    secret_ciphertext      BYTEA,
    secret_key_id          TEXT CHECK (secret_key_id IS NULL OR length(secret_key_id) BETWEEN 1 AND 80),
    config_version         INTEGER NOT NULL DEFAULT 1 CHECK (config_version >= 1),
    credentials_version    INTEGER NOT NULL DEFAULT 1 CHECK (credentials_version >= 1),
    status                 TEXT NOT NULL DEFAULT 'untested' CHECK (status IN
                             ('untested','connected','connected_with_warnings','connection_failed','authentication_failed',
                              'configuration_invalid','connection_lost')),
    last_tested_at         TIMESTAMPTZ,
    last_success_at        TIMESTAMPTZ,
    last_test_credentials_version INTEGER,
    created_by             BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    updated_by             BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    created_at             TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at             TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK ((secret_ciphertext IS NULL) = (secret_key_id IS NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_bms_connections_name ON bms_connections(name_key);
CREATE INDEX IF NOT EXISTS idx_bms_connections_building ON bms_connections(building_id);

CREATE TABLE IF NOT EXISTS bms_connection_tests (
    test_id              BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    connection_id        UUID NOT NULL REFERENCES bms_connections(connection_id) ON DELETE CASCADE,
    tested_at            TIMESTAMPTZ NOT NULL DEFAULT now(),
    duration_ms          INTEGER NOT NULL CHECK (duration_ms >= 0),
    -- every status a test outcome can take, including connection_lost (a failure after an earlier success): the same set as bms_connections.status
    -- minus 'untested', which is a state, never an outcome. tests/unit/test_bms_connections_api.py pins this against the classifier.
    status               TEXT NOT NULL CHECK (status IN ('connected','connected_with_warnings','connection_failed','authentication_failed',
                                                         'configuration_invalid','connection_lost')),
    ok                   BOOLEAN NOT NULL,
    category             TEXT CHECK (category IS NULL OR length(category) <= 40),
    code                 TEXT CHECK (code IS NULL OR length(code) <= 60),
    failed_stage         TEXT CHECK (failed_stage IS NULL OR length(failed_stage) <= 40),
    warnings             TEXT[] NOT NULL DEFAULT '{}',
    stages               JSONB NOT NULL DEFAULT '[]'::JSONB,
    config_version       INTEGER NOT NULL,
    credentials_version  INTEGER NOT NULL,
    requested_by         BIGINT REFERENCES users(user_id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_bms_connection_tests_recent ON bms_connection_tests(connection_id, tested_at DESC, test_id DESC);

INSERT INTO schema_migrations(version) VALUES ('032_bms_connections')
ON CONFLICT (version) DO NOTHING;
COMMIT;
