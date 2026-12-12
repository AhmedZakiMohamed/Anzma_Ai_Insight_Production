-- Additive identity and scoped role foundation. Existing bearer access is not
-- converted automatically; managed-auth rollout requires an explicit migration
-- and bootstrap procedure before user endpoints are enabled.
BEGIN;

CREATE TABLE IF NOT EXISTS app_users (
    user_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email            TEXT NOT NULL,
    display_name     TEXT NOT NULL CHECK (length(btrim(display_name)) BETWEEN 1 AND 160),
    password_hash    TEXT NOT NULL,
    active           BOOLEAN NOT NULL DEFAULT TRUE,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_login_at    TIMESTAMPTZ,
    CHECK (length(email) BETWEEN 3 AND 320),
    CHECK (position('@' in email) > 1)
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_app_users_email_ci ON app_users(lower(email));

CREATE TABLE IF NOT EXISTS app_roles (
    role_code        TEXT PRIMARY KEY,
    display_name     TEXT NOT NULL,
    enabled          BOOLEAN NOT NULL DEFAULT TRUE,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

INSERT INTO app_roles(role_code, display_name) VALUES
    ('administrator', 'Administrator'),
    ('integration_administrator', 'Integration Administrator'),
    ('security_administrator', 'Security Administrator'),
    ('security_guard', 'Security Guard'),
    ('maintenance_engineer', 'Maintenance Engineer'),
    ('operations_manager', 'Operations Manager'),
    ('operation_team', 'Operation Team'),
    ('executive', 'Executive')
ON CONFLICT (role_code) DO NOTHING;

CREATE TABLE IF NOT EXISTS app_user_role_grants (
    grant_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id           UUID NOT NULL REFERENCES app_users(user_id) ON DELETE RESTRICT,
    role_code         TEXT NOT NULL REFERENCES app_roles(role_code) ON DELETE RESTRICT,
    building_codes    TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[],
    system_codes      TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[],
    data_categories   TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[],
    granted_by        UUID REFERENCES app_users(user_id) ON DELETE SET NULL,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    revoked_at        TIMESTAMPTZ,
    CHECK (array_position(building_codes, '') IS NULL),
    CHECK (array_position(system_codes, '') IS NULL),
    CHECK (array_position(data_categories, '') IS NULL)
);
CREATE INDEX IF NOT EXISTS idx_app_user_role_grants_active
    ON app_user_role_grants(user_id, role_code) WHERE revoked_at IS NULL;

CREATE TABLE IF NOT EXISTS app_sessions (
    session_hash      CHAR(64) PRIMARY KEY CHECK (session_hash ~ '^[0-9a-f]{64}$'),
    csrf_hash         CHAR(64) NOT NULL CHECK (csrf_hash ~ '^[0-9a-f]{64}$'),
    user_id           UUID NOT NULL REFERENCES app_users(user_id) ON DELETE RESTRICT,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at        TIMESTAMPTZ NOT NULL,
    last_seen_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    revoked_at        TIMESTAMPTZ,
    CHECK (expires_at > created_at)
);
CREATE INDEX IF NOT EXISTS idx_app_sessions_active_user
    ON app_sessions(user_id, expires_at) WHERE revoked_at IS NULL;

CREATE TABLE IF NOT EXISTS app_authorization_audit (
    audit_id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    actor_user_id     UUID REFERENCES app_users(user_id) ON DELETE SET NULL,
    action_code       TEXT NOT NULL CHECK (length(action_code) BETWEEN 1 AND 80),
    subject_type      TEXT NOT NULL CHECK (length(subject_type) BETWEEN 1 AND 80),
    subject_id        TEXT,
    scope             JSONB NOT NULL DEFAULT '{}'::JSONB,
    outcome           TEXT NOT NULL CHECK (outcome IN ('SUCCESS','DENIED','FAILED')),
    correlation_id    TEXT,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_app_authorization_audit_recent
    ON app_authorization_audit(created_at DESC, audit_id DESC);

INSERT INTO schema_migrations(version) VALUES ('016_managed_identity_rbac')
ON CONFLICT (version) DO NOTHING;

COMMIT;
