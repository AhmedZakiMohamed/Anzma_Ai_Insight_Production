-- 036_tickets.sql
-- Ticket system (docs/plans/specs/tickets/DESIGN.md): teams, tickets and the three ticket permissions with their default grants.
-- Additive; safe to run twice (a second forced run also restores a default grant an administrator removed).
-- A team's authority is one existing role; members receive it through user_roles (written by the Identity box, not here).
BEGIN;

CREATE TABLE IF NOT EXISTS teams (
    team_id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name            TEXT NOT NULL,
    helps_with      TEXT NOT NULL DEFAULT '',
    role_id         BIGINT NOT NULL REFERENCES roles(role_id) ON DELETE RESTRICT,
    leader_user_id  BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    manager_user_id BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    on_duty_user_id BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    urgent_hours    INT NOT NULL,
    normal_hours    INT NOT NULL,
    low_hours       INT NOT NULL,
    is_default      BOOLEAN NOT NULL DEFAULT false,
    notes           TEXT NOT NULL DEFAULT '',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT ck_teams_name_not_blank CHECK (btrim(name) <> ''),
    CONSTRAINT ck_teams_hours CHECK (urgent_hours > 0 AND normal_hours > 0 AND low_hours > 0)
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_teams_name_ci ON teams (lower(name));
CREATE UNIQUE INDEX IF NOT EXISTS uq_teams_one_default ON teams ((true)) WHERE is_default;

CREATE TABLE IF NOT EXISTS team_members (
    team_id BIGINT NOT NULL REFERENCES teams(team_id) ON DELETE CASCADE,
    user_id BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    -- true = this team gave the user its role, so removing them may take it back
    role_granted    BOOLEAN NOT NULL DEFAULT false,
    PRIMARY KEY (team_id, user_id)
);

-- "Gets": whose incidents come to the team. NULL building / system = every one, as in role_scopes.
CREATE TABLE IF NOT EXISTS team_rules (
    team_id          BIGINT NOT NULL REFERENCES teams(team_id) ON DELETE CASCADE,
    building_id      BIGINT REFERENCES buildings(building_id),
    system_type_code TEXT REFERENCES system_types(code),
    min_severity     TEXT NOT NULL,
    CONSTRAINT uq_team_rules UNIQUE NULLS NOT DISTINCT (team_id, building_id, system_type_code),
    CONSTRAINT ck_team_rules_severity CHECK (min_severity IN ('info','warning','critical'))
);

-- One ticket per incident (uq_tickets_incident), however many detection or ticket runs overlap.
CREATE TABLE IF NOT EXISTS tickets (
    ticket_id        BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    title            TEXT NOT NULL,
    kind             TEXT NOT NULL,
    status           TEXT NOT NULL DEFAULT 'new',
    priority         TEXT NOT NULL,
    incident_id      BIGINT REFERENCES incidents(incident_id) ON DELETE SET NULL,
    building_id      BIGINT NOT NULL REFERENCES buildings(building_id),
    system_type_code TEXT REFERENCES system_types(code),
    equipment        TEXT,
    team_id          BIGINT NOT NULL REFERENCES teams(team_id) ON DELETE RESTRICT,
    owner_user_id    BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    created_by       BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    due_at           TIMESTAMPTZ NOT NULL,
    notes            TEXT NOT NULL DEFAULT '',
    reason           TEXT,
    resolved_by      BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    resolved_at      TIMESTAMPTZ,
    CONSTRAINT ck_tickets_kind CHECK (kind IN ('incident','request')),
    CONSTRAINT ck_tickets_status CHECK (status IN ('new','in_progress','resolved')),
    CONSTRAINT ck_tickets_priority CHECK (priority IN ('urgent','normal','low'))
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_tickets_incident ON tickets (incident_id) WHERE incident_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_tickets_team ON tickets (team_id);

CREATE TABLE IF NOT EXISTS ticket_helpers (
    ticket_id BIGINT NOT NULL REFERENCES tickets(ticket_id) ON DELETE CASCADE,
    user_id   BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    PRIMARY KEY (ticket_id, user_id)
);

CREATE TABLE IF NOT EXISTS ticket_messages (
    message_id     BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    ticket_id      BIGINT NOT NULL REFERENCES tickets(ticket_id) ON DELETE CASCADE,
    kind           TEXT NOT NULL,
    text           TEXT NOT NULL,
    author_user_id BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT ck_ticket_messages_kind CHECK (kind IN ('question','answer'))
);
CREATE INDEX IF NOT EXISTS idx_ticket_messages_ticket ON ticket_messages (ticket_id);

CREATE TABLE IF NOT EXISTS ticket_history (
    history_id    BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    ticket_id     BIGINT NOT NULL REFERENCES tickets(ticket_id) ON DELETE CASCADE,
    action        TEXT NOT NULL,
    detail        TEXT NOT NULL DEFAULT '',
    actor_user_id BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_ticket_history_ticket ON ticket_history (ticket_id);

-- Outbox. uq_ticket_emails: one email per ticket, kind, person and event, however many ticks overlap.
-- status: pending (not tried), unsent (tried or no mail settings; tried again), sent, failed (4 attempts), skipped (no longer due).
CREATE TABLE IF NOT EXISTS ticket_emails (
    email_id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    ticket_id         BIGINT NOT NULL REFERENCES tickets(ticket_id) ON DELETE CASCADE,
    kind              TEXT NOT NULL,
    recipient_user_id BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    event             TEXT NOT NULL,
    note              TEXT NOT NULL DEFAULT '',
    actor_user_id     BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    status            TEXT NOT NULL DEFAULT 'pending',
    attempts          INT NOT NULL DEFAULT 0,
    created_at        TIMESTAMPTZ NOT NULL,
    sent_at           TIMESTAMPTZ,
    CONSTRAINT uq_ticket_emails UNIQUE (ticket_id, kind, recipient_user_id, event),
    CONSTRAINT ck_ticket_emails_kind CHECK
        (kind IN ('assigned','question','answer','due_soon','due','resolved','reopened')),
    CONSTRAINT ck_ticket_emails_status CHECK (status IN ('pending','unsent','sent','failed','skipped'))
);
CREATE INDEX IF NOT EXISTS idx_ticket_emails_open ON ticket_emails (email_id) WHERE status IN ('pending','unsent');

INSERT INTO permissions (permission_code, category, description, is_sensitive) VALUES
  ('teams.manage',   'tickets', 'Create and change ticket teams and who receives their tickets', true),
  ('tickets.create', 'tickets', 'Open request tickets',                                           false),
  ('tickets.view',   'tickets', 'View tickets',                                                   false)
ON CONFLICT (permission_code) DO NOTHING;

-- 017 seeds the Administrator only when the role is new, so an existing install needs these rows here.
INSERT INTO role_permissions (role_id, permission_code)
SELECT r.role_id, p.permission_code
  FROM roles r CROSS JOIN permissions p
 WHERE r.is_system AND r.name = 'Administrator'
   AND p.permission_code IN ('teams.manage','tickets.create','tickets.view')
ON CONFLICT DO NOTHING;

INSERT INTO role_permissions (role_id, permission_code)
SELECT rp.role_id, 'tickets.view' FROM role_permissions rp WHERE rp.permission_code = 'incidents.view'
ON CONFLICT DO NOTHING;

INSERT INTO role_permissions (role_id, permission_code)
SELECT r.role_id, 'tickets.create' FROM roles r
 WHERE r.is_system AND r.name IN ('Operation','Maintenance','Technical')
ON CONFLICT DO NOTHING;

INSERT INTO schema_migrations(version) VALUES ('036_tickets')
ON CONFLICT (version) DO NOTHING;

COMMIT;

-- Manual rollback (never run automatically; DESTROYS every team and ticket):
--   BEGIN;
--   DROP TABLE IF EXISTS ticket_emails, ticket_history, ticket_messages, ticket_helpers, tickets, team_rules, team_members, teams;
--   DELETE FROM role_permissions WHERE permission_code IN ('teams.manage','tickets.create','tickets.view');
--   DELETE FROM permissions WHERE permission_code IN ('teams.manage','tickets.create','tickets.view');
--   DELETE FROM schema_migrations WHERE version = '036_tickets';
--   COMMIT;
