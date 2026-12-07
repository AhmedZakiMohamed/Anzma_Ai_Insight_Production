-- One-time account invitation and administrator-issued password reset tokens.
-- Additive and idempotent. Only SHA-256 token digests are stored.
BEGIN;

CREATE TABLE IF NOT EXISTS account_tokens (
    account_token_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id          BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    purpose          TEXT NOT NULL CHECK (purpose IN ('invite', 'password_reset')),
    token_hash       TEXT NOT NULL UNIQUE CHECK (token_hash ~ '^[0-9a-f]{64}$'),
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at       TIMESTAMPTZ NOT NULL,
    used_at          TIMESTAMPTZ,
    revoked_at       TIMESTAMPTZ,
    created_by       BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    CONSTRAINT ck_account_tokens_expiry CHECK (expires_at > created_at),
    CONSTRAINT ck_account_tokens_used_revoked CHECK (used_at IS NULL OR revoked_at IS NULL)
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_account_tokens_one_open_invite
    ON account_tokens(user_id)
    WHERE purpose = 'invite' AND used_at IS NULL AND revoked_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_account_tokens_user_purpose
    ON account_tokens(user_id, purpose, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_account_tokens_expiry
    ON account_tokens(expires_at) WHERE used_at IS NULL AND revoked_at IS NULL;

INSERT INTO schema_migrations(version) VALUES ('019_account_tokens')
ON CONFLICT (version) DO NOTHING;
COMMIT;
