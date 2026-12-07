-- 018_user_sessions.sql  (DRAFT for review)  Server-side login sessions for local accounts (RBAC step 3).
-- Additive + idempotent. Creates 1 new table and its indexes. No existing table, view or row is altered.
-- Numbered 018 because 016 is reserved and 017 is users/roles/permissions. Change the number if 018 is taken.
--
-- MODEL
--   * The browser cookie holds a random session token. Only its SHA-256 hex digest is stored here, so a copy of this
--     table (a backup, a SQL injection read) cannot be replayed as a login.
--   * A session is valid only while: revoked_at IS NULL, expires_at is in the future, AND the user is still 'active'
--     and not past users.expires_at. The last two are checked on EVERY request in the API, so disabling a user takes
--     effect immediately even though their session row still exists.
--   * expires_at is an absolute limit (set at login: now + ANZMA_SESSION_HOURS, capped at users.expires_at).
--   * Rows are deleted with their user (ON DELETE CASCADE). Expired rows are purged opportunistically at login.
BEGIN;

CREATE TABLE IF NOT EXISTS user_sessions (
    session_id   BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id      BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    token_hash   TEXT NOT NULL,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at   TIMESTAMPTZ NOT NULL,
    revoked_at   TIMESTAMPTZ,
    source_ip    TEXT,
    user_agent   TEXT,
    CONSTRAINT uq_user_sessions_token_hash UNIQUE (token_hash),
    CONSTRAINT ck_user_sessions_expiry CHECK (expires_at > created_at),
    CONSTRAINT ck_user_sessions_hash_hex CHECK (token_hash ~ '^[0-9a-f]{64}$')
);
CREATE INDEX IF NOT EXISTS idx_user_sessions_user_live ON user_sessions(user_id) WHERE revoked_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_user_sessions_expires_at ON user_sessions(expires_at);

INSERT INTO schema_migrations(version) VALUES ('018_user_sessions')
ON CONFLICT (version) DO NOTHING;

COMMIT;

-- Manual rollback (never run automatically; signs every user out):
--   BEGIN;
--   DROP TABLE IF EXISTS user_sessions;
--   DELETE FROM schema_migrations WHERE version = '018_user_sessions';
--   COMMIT;
